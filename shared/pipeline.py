from __future__ import annotations
import logging
import os
from dataclasses import dataclass
from typing import Callable, Iterable
import pandas as pd
from openai import AzureOpenAI
from dotenv import load_dotenv

from .extractor import extract_page
from .pdf_utils import PageData, load_pdf_pages
from .schema import CONTEXT_FIELDS, FULL_COLUMNS, ActiveProductState
from .excel_builder import write_excel

load_dotenv()
logger = logging.getLogger(__name__)

AZURE_OPENAI_API_VERSION = os.getenv("AZURE_OPENAI_API_VERSION", "2024-12-01-preview")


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
            "AZURE_OPENAI_API_KEY in .env before running."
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
    deployment = os.getenv("AZURE_OPENAI_DEPLOYMENT", "gpt-4o-mini")
    pages = load_pdf_pages(pdf_path, dpi=dpi)

    if page_range is not None:
        wanted = set(page_range)
        pages = [p for p in pages if p.page_number in wanted]

    running_context: dict = {f: "" for f in CONTEXT_FIELDS}
    active_state = ActiveProductState()

    all_rows: list[dict] = []
    usage = TokenUsage()

    total = len(pages)
    for idx, page in enumerate(pages, start=1):
        merged_context = {
            **running_context,
            "active_product_state": active_state.to_dict(),
        }

        result = extract_page(client, deployment, page, merged_context)

        usage.input_tokens += result.input_tokens
        usage.output_tokens += result.output_tokens

        if progress_callback:
            # Check callback signature compatibility
            try:
                progress_callback(idx, total, page, usage, result.input_tokens, result.output_tokens)
            except TypeError:
                progress_callback(idx, total, page, usage)


        for k, v in result.context_updates.items():
            if v not in (None, ""):
                running_context[k] = v
                if k == "Brand Name":
                    active_state.brand_name = v
                elif k == "Currency":
                    active_state.currency = v
                elif k == "PL Year":
                    active_state.pl_year = v
                elif k == "Date":
                    active_state.date = v

        continuation = result.active_product_continuation
        if isinstance(continuation, dict):
            if continuation.get("active_product_name"):
                active_state.active_product_name = continuation.get("active_product_name", "")
            if continuation.get("active_product_code"):
                active_state.active_product_code = continuation.get("active_product_code", "")
            if continuation.get("active_furniture_type"):
                active_state.active_furniture_type = continuation.get("active_furniture_type", "")
            if continuation.get("active_dimensions") and isinstance(continuation.get("active_dimensions"), dict):
                active_state.active_dimensions = continuation.get("active_dimensions", {})

        for row in result.rows:
            for k in CONTEXT_FIELDS:
                if not row.get(k):
                    row[k] = running_context.get(k, "")

            if not row.get("Product Name on pricelist") and active_state.active_product_name:
                row["Product Name on pricelist"] = active_state.active_product_name
            if not row.get("Product Code") and active_state.active_product_code:
                row["Product Code"] = active_state.active_product_code
            if not row.get("Furniture Type") and active_state.active_furniture_type:
                row["Furniture Type"] = active_state.active_furniture_type

            if active_state.active_dimensions:
                for dim_key, dim_val in active_state.active_dimensions.items():
                    if dim_key in row and not row.get(dim_key):
                        row[dim_key] = dim_val

            if row.get("Product Name on pricelist"):
                active_state.active_product_name = row.get("Product Name on pricelist", "")
            if row.get("Product Code"):
                active_state.active_product_code = row.get("Product Code", "")

            row["_source_page"] = page.page_number
            row["_confidence"] = result.confidence
            row["_needs_review"] = result.needs_review
            row["_review_reason"] = result.review_reason
            all_rows.append(row)

        if result.needs_review and not result.rows:
            all_rows.append(
                {
                    **{
                        c: ""
                        for c in FULL_COLUMNS
                        if c not in ("_source_page", "_confidence", "_needs_review", "_review_reason")
                    },
                    "_source_page": page.page_number,
                    "_confidence": result.confidence,
                    "_needs_review": True,
                    "_review_reason": result.review_reason or "no_products_found",
                }
            )

    df = pd.DataFrame(all_rows, columns=FULL_COLUMNS)
    logger.info(
        "Token usage — pages: %d, input: %d, output: %d, total: %d",
        total,
        usage.input_tokens,
        usage.output_tokens,
        usage.total_tokens,
    )
    return df, usage
