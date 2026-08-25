from __future__ import annotations
import json
import re
from dataclasses import dataclass, field
from typing import Any, Dict, Tuple
from openai import AzureOpenAI

from .pdf_utils import PageData
from .schema import COLUMNS, CONTEXT_FIELDS, COLUMN_KEY_MAP, ActiveProductState

# SYSTEM PROMPT

SYSTEM_PROMPT = f"""
You are a meticulous data-extraction engine for furniture industry pricelists
(Italian, European, and global export/English formats).

You will be shown ONE page of a multi-page pricelist PDF as:
1. An image of the page.
2. Raw text extracted from the page.
3. A JSON object containing known context and active product state carried forward from preceding pages.

Your job is to extract EVERY priceable product/variant row visible on this page.

MULTI-PAGE PRODUCT CONTINUATION RULE:
- Often, a product's main header (Product Name, Product Code, Dimensions, Furniture Type) appears at the bottom of Page N, while its price table or finish categories (Cat.1, Cat.2, Pelle, Fabric) spill over onto Page N+1.
- If this page starts with a price/category table or continuation rows without repeating the Product Name/Code, use the "active_product_continuation" values from preceding pages to fill Product Name, Product Code, Dimensions, and Furniture Type.
- If a NEW product header or section appears on this page, switch to the new product details and update "active_product_continuation".

READING ORDER:
- Read the page from TOP to BOTTOM.
- Within the same horizontal level, read from LEFT to RIGHT.
- If a product has multiple price/category rows, emit those rows in the exact order in which they appear under that product.
- Finish all rows for the first product before moving to the next product.
- NEVER group rows by upholstery/fabric/leather category across different products.
- NEVER sort rows by category.

COLUMN SCHEMA:
Use these exact keys in every product object:
{json.dumps(COLUMNS, ensure_ascii=False)}

CONTEXT & CONTINUATION FIELDS:
- Running Context Fields: {json.dumps(CONTEXT_FIELDS, ensure_ascii=False)}
- If this page explicitly updates Brand Name, Currency, PL Year, or Date, include them in "context_updates".

DOMAIN RULES:
- "COM" / "tessuto CLIENTE" = customer's own material (frame-only price).
- "tessuto" = fabric.
- "pelle" = leather.
- Numbered categories such as Cat.1, Cat.2, Cat.3 ... are fabric/finish grades.
- Lettered categories such as Cat.E, Cat.F ... Cat.M are leather / finish grades.
- Store category codes in "Finish Code". Do NOT put Cat.1, Cat.2, Cat.E, Cat.F into "Upholstery".
- "Upholstery" describes explicit material composition (e.g. Velvet, Top Grain Leather, Cotton). If only a category code is present, keep "Upholstery" empty and put category code in "Finish Code".
- If a page shows "-" for a material/price combination, that combination is NOT available. Do NOT emit a row for it.
- Shared product information (product name, dimensions, product code, furniture type) must be repeated in every corresponding price row.
- If a numeric field is not present, use an empty string "".
- NEVER invent numbers, prices, or codes.

DIMENSIONS:
- Technical drawings/text may give length/width, depth/breadth, height, seat height.
- If dimensions are in inches, convert to centimeters.
- If dimensions are already in centimeters, keep as numeric centimeters.

CRITICAL OUTPUT REQUIREMENT:
You MUST return valid JSON. Do NOT use markdown fences or prose.

OUTPUT FORMAT:
{{
  "context_updates": {{
    "Brand Name": "<new value if updated>",
    "Currency": "<new value if updated>",
    "PL Year": "<new value if updated>",
    "Date": "<new value if updated>"
  }},
  "active_product_continuation": {{
    "active_product_name": "<name of product continuing to next page, or empty if page ended cleanly>",
    "active_product_code": "<code of product continuing to next page, or empty>",
    "active_furniture_type": "<furniture type>",
    "active_dimensions": {{
      "Length (cm)": "",
      "Breadth (cm)": "",
      "Height (cm)": "",
      "Seat Height": ""
    }}
  }},
  "products": [
    {{
      "Brand Name": "",
      "Product Name on pricelist": "",
      "Furniture Type": "",
      "Product Code": "",
      "Length (cm)": "",
      "Breadth (cm)": "",
      "Height (cm)": "",
      "Seat Height": "",
      "Upholstery": "",
      "Finish": "",
      "Finish Code": "",
      "Currency": "",
      "List Price ": "",
      "Other Material (Comments)": "",
      "Special Feature": "",
      "Additional Price": "",
      "CBM": "",
      "Product Weight (Kg)": "",
      "PL Year": "",
      "Date": ""
    }}
  ],
  "confidence": "high" | "medium" | "low",
  "needs_review": true | false,
  "review_reason": "<short reason, empty string if false>"
}}
"""

@dataclass
class ExtractionResult:
    page_number: int
    rows: list[dict] = field(default_factory=list)
    context_updates: dict = field(default_factory=dict)
    active_product_continuation: dict = field(default_factory=dict)
    confidence: str = "medium"
    needs_review: bool = False
    review_reason: str = ""
    raw_error: str | None = None
    input_tokens: int = 0
    output_tokens: int = 0


def _strip_code_fences(text: str) -> str:
    text = text.strip()
    text = re.sub(r"^\s*```(?:json)?\s*", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\s*```\s*$", "", text, flags=re.IGNORECASE)
    return text.strip()


def _normalize_product(row: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(row, dict):
        return {}

    normalized = {}
    raw_keys_map = {str(k).strip(): v for k, v in row.items()}

    for col in COLUMNS:
        col_clean = col.strip()
        value = raw_keys_map.get(col_clean, "")
        if value is None:
            value = ""
        normalized[col] = str(value).strip()

    upholstery = str(normalized.get("Upholstery", "")).strip()
    finish_code = str(normalized.get("Finish Code", "")).strip()

    category_pattern = re.compile(
        r"^(?:cat(?:egory)?\.?\s*[A-Za-z0-9]+|[A-Za-z]\s*-\s*[A-Za-z])$",
        re.IGNORECASE,
    )

    if upholstery and not finish_code and category_pattern.match(upholstery):
        normalized["Finish Code"] = upholstery
        normalized["Upholstery"] = ""

    return normalized


def _normalize_result(data: dict[str, Any]) -> tuple[list[dict], dict, dict]:
    if not isinstance(data, dict):
        raise ValueError("Model response is not a JSON object")

    products = data.get("products", [])
    if products is None:
        products = []
    if not isinstance(products, list):
        raise ValueError("'products' must be a list")

    normalized_rows = []
    for product in products:
        if not isinstance(product, dict):
            continue
        normalized = _normalize_product(product)
        if normalized:
            normalized_rows.append(normalized)

    context_updates = data.get("context_updates", {})
    if not isinstance(context_updates, dict):
        context_updates = {}

    active_continuation = data.get("active_product_continuation", {})
    if not isinstance(active_continuation, dict):
        active_continuation = {}

    return normalized_rows, context_updates, active_continuation


def _parse_response(text: str) -> tuple[list[dict], dict, dict, dict]:
    cleaned = _strip_code_fences(text)
    if not cleaned:
        raise ValueError("Model returned an empty response")

    try:
        data = json.loads(cleaned)
    except json.JSONDecodeError as exc:
        raise ValueError(f"Invalid JSON returned by model: {exc}") from exc

    rows, context_updates, active_continuation = _normalize_result(data)
    return rows, context_updates, active_continuation, data


def _build_user_content(
    page: PageData,
    running_context: dict,
    retry: bool = False,
):
    retry_instruction = ""
    if retry:
        retry_instruction = """
IMPORTANT RETRY:
The previous extraction attempt did not produce valid complete JSON.
Retry the extraction carefully. Return ONE COMPLETE VALID JSON OBJECT.
"""

    return [
        {
            "type": "image_url",
            "image_url": {
                "url": f"data:image/png;base64,{page.image_b64}",
                "detail": "high",
            },
        },
        {
            "type": "text",
            "text": (
                f"Known context & Active Product State so far:\n"
                f"{json.dumps(running_context, ensure_ascii=False)}\n\n"
                f"Raw extracted text from this page:\n"
                f"{page.text[:5000]}\n\n"
                f"{retry_instruction}"
            ),
        },
    ]


def _call_extraction(
    client: AzureOpenAI,
    deployment: str,
    page: PageData,
    running_context: dict,
    max_completion_tokens: int,
    retry: bool = False,
):
    user_content = _build_user_content(
        page=page,
        running_context=running_context,
        retry=retry,
    )

    response = client.chat.completions.create(
        model=deployment,
        max_completion_tokens=max_completion_tokens,
        response_format={"type": "json_object"},
        messages=[
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": user_content},
        ],
    )

    usage = response.usage
    input_tokens = usage.prompt_tokens if usage else 0
    output_tokens = usage.completion_tokens if usage else 0
    text = response.choices[0].message.content or ""

    return text, input_tokens, output_tokens


def extract_page(
    client: AzureOpenAI,
    deployment: str,
    page: PageData,
    running_context: dict,
) -> ExtractionResult:

    total_input_tokens = 0
    total_output_tokens = 0

    try:
        text, input_tokens, output_tokens = _call_extraction(
            client=client,
            deployment=deployment,
            page=page,
            running_context=running_context,
            max_completion_tokens=16000,
            retry=False,
        )

        total_input_tokens += input_tokens
        total_output_tokens += output_tokens

        rows, context_updates, active_continuation, data = _parse_response(text)

        return ExtractionResult(
            page_number=page.page_number,
            rows=rows,
            context_updates=context_updates,
            active_product_continuation=active_continuation,
            confidence=data.get("confidence", "medium"),
            needs_review=bool(data.get("needs_review", False)),
            review_reason=data.get("review_reason", ""),
            input_tokens=total_input_tokens,
            output_tokens=total_output_tokens,
        )

    except Exception as first_error:
        try:
            text, input_tokens, output_tokens = _call_extraction(
                client=client,
                deployment=deployment,
                page=page,
                running_context=running_context,
                max_completion_tokens=24000,
                retry=True,
            )

            total_input_tokens += input_tokens
            total_output_tokens += output_tokens

            rows, context_updates, active_continuation, data = _parse_response(text)

            return ExtractionResult(
                page_number=page.page_number,
                rows=rows,
                context_updates=context_updates,
                active_product_continuation=active_continuation,
                confidence=data.get("confidence", "medium"),
                needs_review=bool(data.get("needs_review", False)),
                review_reason=data.get("review_reason", ""),
                input_tokens=total_input_tokens,
                output_tokens=total_output_tokens,
            )

        except Exception as second_error:
            return ExtractionResult(
                page_number=page.page_number,
                rows=[],
                context_updates={},
                active_product_continuation={},
                confidence="low",
                needs_review=True,
                review_reason=(
                    f"extraction_failed_after_retry: "
                    f"first_attempt={first_error}; retry_attempt={second_error}"
                ),
                raw_error=str(second_error),
                input_tokens=total_input_tokens,
                output_tokens=total_output_tokens,
            )
