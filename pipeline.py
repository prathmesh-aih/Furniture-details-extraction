from __future__ import annotations
import logging
import os
from dataclasses import dataclass
from typing import Callable, Iterable
import pandas as pd
from openai import AzureOpenAI
from dotenv import load_dotenv
from extractor import extract_page
from pdf_utils import PageData, load_pdf_pages
from schema import CONTEXT_FIELDS, FULL_COLUMNS

load_dotenv()  
logger = logging.getLogger(__name__)

# Azure OpenAI API version
AZURE_OPENAI_API_VERSION = os.getenv("AZURE_OPENAI_API_VERSION")

@dataclass
class TokenUsage:
    input_tokens: int = 0
    output_tokens: int = 0

    @property
    def total_tokens(self) -> int:
        return self.input_tokens + self.output_tokens

def _build_azure_client() -> AzureOpenAI:
    endpoint = os.environ.get("AZURE_OPENAI_ENDPOINT")
    api_key = os.environ.get("AZURE_OPENAI_API_KEY")
    if not endpoint or not api_key:
        raise RuntimeError(
            "Missing Azure OpenAI credentials. Set AZURE_OPENAI_ENDPOINT and "
            "AZURE_OPENAI_API_KEY as environment variables before running."
        )
    return AzureOpenAI(
        azure_endpoint=endpoint,
        api_key=api_key,
        api_version=AZURE_OPENAI_API_VERSION,
    )

def run_pipeline(
    pdf_path: str,
    dpi: int = 150,
    page_range: Iterable[int] | None = None,
    progress_callback: Callable[[int, int, PageData, TokenUsage], None] | None = None,
) -> tuple[pd.DataFrame, TokenUsage]:
    
    client = _build_azure_client()
    deployment = os.getenv("AZURE_OPENAI_DEPLOYMENT")
    pages = load_pdf_pages(pdf_path, dpi=dpi)

    if page_range is not None:
        wanted = set(page_range)
        pages = [p for p in pages if p.page_number in wanted]

    running_context: dict = {f: "" for f in CONTEXT_FIELDS}
    all_rows: list[dict] = []
    usage = TokenUsage()

    total = len(pages)
    for idx, page in enumerate(pages, start=1):
        result = extract_page(client, deployment, page, running_context)

        usage.input_tokens += result.input_tokens
        usage.output_tokens += result.output_tokens

        if progress_callback:
            progress_callback(idx, total, page, usage)

        # Update running context with anything new this page revealed.
        for k, v in result.context_updates.items():
            if v not in (None, ""):
                running_context[k] = v

        for row in result.rows:
            # Backfill any context field the row itself left blank.
            for k in CONTEXT_FIELDS:
                if not row.get(k):
                    row[k] = running_context.get(k, "")

            row["_source_page"] = page.page_number
            row["_confidence"] = result.confidence
            row["_needs_review"] = result.needs_review
            row["_review_reason"] = result.review_reason
            all_rows.append(row)

        # A page can also be flagged for review with zero rows
        if result.needs_review and not result.rows:
            all_rows.append(
                {
                    **{c: "" for c in FULL_COLUMNS if c not in (
                        "_source_page", "_confidence", "_needs_review", "_review_reason"
                    )},
                    "_source_page": page.page_number,
                    "_confidence": result.confidence,
                    "_needs_review": True,
                    "_review_reason": result.review_reason or "no_products_found",
                }
            )

    df = pd.DataFrame(all_rows, columns=FULL_COLUMNS)
    logger.info(
        "Token usage — pages: %d, input: %d, output: %d, total: %d",
        total, usage.input_tokens, usage.output_tokens, usage.total_tokens,
    )
    return df, usage

def write_excel(df: pd.DataFrame, output_path: str) -> None:
    with pd.ExcelWriter(output_path, engine="openpyxl") as writer:
        df.to_excel(writer, sheet_name="All Products", index=False)

        review_df = df[df["_needs_review"] == True]  # noqa: E712
        if not review_df.empty:
            review_df.to_excel(writer, sheet_name="Needs Review", index=False)

        # Light auto-width formatting
        for sheet_name in writer.sheets:
            ws = writer.sheets[sheet_name]
            for col_cells in ws.columns:
                length = max(
                    (len(str(c.value)) for c in col_cells if c.value is not None),
                    default=10,
                )
                ws.column_dimensions[col_cells[0].column_letter].width = min(
                    max(length + 2, 10), 45
                )
