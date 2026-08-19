from __future__ import annotations
import json
import re
from dataclasses import dataclass, field
from typing import Any
from openai import AzureOpenAI
from pdf_utils import PageData
from schema import COLUMNS, CONTEXT_FIELDS

# SYSTEM PROMPT

SYSTEM_PROMPT = f"""
You are a meticulous data-extraction engine for furniture industry pricelists
(Italian and export/English formats).

You will be shown ONE page of a 100+ page pricelist PDF as:
1. An image of the page.
2. Raw text extracted from the page.
3. A JSON object containing known context carried forward from earlier pages.

Your job is to extract EVERY priceable product/variant row visible on this page.

IMPORTANT:
The final output MUST preserve the exact visual reading order of the page.

READING ORDER:
- Read the page from TOP to BOTTOM.
- Within the same horizontal level, read from LEFT to RIGHT.
- If a product has multiple price/category rows, emit those rows in the
  exact order in which they appear under that product.
- Finish all rows for the first product before moving to the next product.
- NEVER group rows by upholstery/fabric/leather category.
- NEVER sort rows by category.
- NEVER reorder rows alphabetically.
- NEVER group identical category codes together across different products.

Example:

If the page visually contains:

Product A
  Cat.1
  Cat.2
  Cat.3

Product B
  Cat.1
  Cat.2

Product C
  Cat.1
  Cat.3

The output MUST be:

A Cat.1
A Cat.2
A Cat.3
B Cat.1
B Cat.2
C Cat.1
C Cat.3

NOT:

A Cat.1
B Cat.1
C Cat.1
A Cat.2
B Cat.2
C Cat.3

COLUMN SCHEMA
Use these exact keys in every product object:

{json.dumps(COLUMNS, ensure_ascii=False)}

CONTEXT FIELDS
These fields often appear on one page, such as a cover page or section header,
but apply to many subsequent pages:

{json.dumps(CONTEXT_FIELDS, ensure_ascii=False)}

If this page explicitly states or changes one of these context fields,
update it in "context_updates".

If this page does NOT explicitly state/change a context field:
- Do NOT invent it.
- Do NOT modify it.
- Leave it out of "context_updates".
- The caller will continue using the previous known value.

DOMAIN RULES
- "COM" / "tessuto CLIENTE" = customer's own material (frame-only price).
- "tessuto" = fabric.
- "pelle" = leather.
- Numbered categories such as Cat.1, Cat.2, Cat.3 ... are usually fabric grades.
- Lettered categories such as Cat.E, Cat.F ... Cat.M are usually leather /
  simil-leather grades.
- The category code itself MUST be stored in the "Finish Code" field.
- DO NOT put Cat.1, Cat.2, Cat.E, Cat.F, etc. in "Upholstery".
- "Upholstery" should describe the actual upholstery/material information
  when it is explicitly present.
- If only a category code is present and there is no separate upholstery
  description, keep "Upholstery" empty and put the category code in
  "Finish Code".
- If a page shows "-" for a material/price combination, that combination is
  NOT available. Do NOT emit a row for it.
- Do not create rows for headings, labels, notes, decorative text, or
  non-priceable information.
- Emit one row for each actual priceable product/material/finish combination.
- Shared product information such as product name, dimensions, product code,
  etc. must be repeated in every corresponding price row.
- If a numeric field is not present on the page, use an empty string "".
- NEVER invent plausible-looking numbers.
- NEVER infer a price that is not visible.
- NEVER convert an unavailable "-" into a numeric value.

DIMENSIONS
Technical drawings may contain:
- length/width
- depth/breadth
- height

Read the dimension lines carefully.

If dimensions are in inches, convert them to centimeters.
If dimensions are already in centimeters, keep them in centimeters.

Do not guess dimensions that are unclear.

CRITICAL OUTPUT REQUIREMENT
You MUST return valid JSON.

The JSON must be complete and syntactically valid.

Do NOT return:
- Markdown
- ```json fences
- explanations
- comments
- prose outside JSON

Do NOT stop in the middle of a JSON object.

If there are many rows, continue until every priceable row on the page has
been represented.

Accuracy is more important than brevity.

OUTPUT FORMAT

{{
  "context_updates": {{
    "<context field>": "<new value>"
  }},
  "products": [
    {{
      "<column>": "<value>"
    }}
  ],
  "confidence": "high" | "medium" | "low",
  "needs_review": true | false,
  "review_reason": "<short reason, empty string if false>"
}}

FINAL CHECK BEFORE RESPONDING

Before producing the JSON, internally verify:

1. Every visible priceable row was extracted.
2. Rows are in visual top-to-bottom order.
3. Rows belonging to the same product remain together.
4. Category codes are in "Finish Code".
5. Category codes are NOT incorrectly placed in "Upholstery".
6. "-" combinations were excluded.
7. Missing numeric values are "".
8. Shared product information is repeated.
9. The JSON is complete and valid.
"""

# DATA CLASS
@dataclass
class ExtractionResult:
    page_number: int
    rows: list[dict] = field(default_factory=list)
    context_updates: dict = field(default_factory=dict)
    confidence: str = "medium"
    needs_review: bool = False
    review_reason: str = ""
    raw_error: str | None = None
    input_tokens: int = 0
    output_tokens: int = 0

# HELPERS
def _strip_code_fences(text: str) -> str:
    """
    Remove accidental markdown code fences if the model returns them.
    """

    text = text.strip()

    text = re.sub(
        r"^\s*```(?:json)?\s*",
        "",
        text,
        flags=re.IGNORECASE,
    )

    text = re.sub(
        r"\s*```\s*$",
        "",
        text,
        flags=re.IGNORECASE,
    )

    return text.strip()

def _normalize_product(row: dict[str, Any]) -> dict[str, Any]:
    """
    Guarantee that every expected column exists.

    Also fixes the common mistake where the model puts Cat.X in Upholstery
    instead of Finish Code.
    """

    if not isinstance(row, dict):
        return {}

    # Guarantee every column exists.
    normalized = {}

    for col in COLUMNS:
        value = row.get(col, "")

        if value is None:
            value = ""

        normalized[col] = value

    # Safety correction:
    # If the model incorrectly put a category code into Upholstery and
    # Finish Code is empty, move it to Finish Code.

    upholstery = str(normalized.get("Upholstery", "")).strip()
    finish_code = str(normalized.get("Finish Code", "")).strip()

    category_pattern = re.compile(
        r"^(?:cat(?:egory)?\.?\s*[A-Za-z0-9]+|"
        r"[A-Za-z]\s*-\s*[A-Za-z])$",
        re.IGNORECASE,
    )

    if (
        upholstery
        and not finish_code
        and category_pattern.match(upholstery)
    ):
        normalized["Finish Code"] = upholstery
        normalized["Upholstery"] = ""

    return normalized

def _normalize_result(data: dict[str, Any]) -> tuple[list[dict], dict]:
    """
    Validate and normalize the model response.
    """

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

    if context_updates is None:
        context_updates = {}

    if not isinstance(context_updates, dict):
        context_updates = {}

    return normalized_rows, context_updates

# RESPONSE PARSER
def _parse_response(text: str) -> tuple[list[dict], dict, dict]:
    """
    Parse and validate the JSON returned by the model.

    Returns:
        rows,
        context_updates,
        full_data
    """

    cleaned = _strip_code_fences(text)

    if not cleaned:
        raise ValueError("Model returned an empty response")

    try:
        data = json.loads(cleaned)
    except json.JSONDecodeError as exc:
        raise ValueError(
            f"Invalid JSON returned by model: {exc}"
        ) from exc

    rows, context_updates = _normalize_result(data)

    return rows, context_updates, data

# USER PROMPT
def _build_user_content(
    page: PageData,
    running_context: dict,
    retry: bool = False,
):
    """
    Build multimodal user content.

    On retry we explicitly tell the model that the previous attempt failed
    because the response could not be parsed, so it must prioritize producing
    a complete valid JSON response.
    """
    retry_instruction = ""

    if retry:
        retry_instruction = """
IMPORTANT RETRY:

The previous extraction attempt did not produce valid complete JSON.

Retry the extraction carefully.

Do NOT output partial JSON.
Do NOT stop in the middle of an array.
Do NOT use markdown.
Do NOT explain the extraction.

Return ONE COMPLETE VALID JSON OBJECT.

You must still preserve the exact visual top-to-bottom product order.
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
                f"Known context so far "
                f"(carry forward unless this page updates it):\n"
                f"{json.dumps(running_context, ensure_ascii=False)}\n\n"
                f"Raw extracted text from this page "
                f"(may be empty or noisy; use as a hint only):\n"
                f"{page.text[:5000]}\n\n"
                f"{retry_instruction}"
            ),
        },
    ]


# SINGLE MODEL ATTEMPT

def _call_extraction(
    client: AzureOpenAI,
    deployment: str,
    page: PageData,
    running_context: dict,
    max_completion_tokens: int,
    retry: bool = False,
):
    """
    Make one Azure OpenAI extraction call.
    """

    user_content = _build_user_content(
        page=page,
        running_context=running_context,
        retry=retry,
    )

    response = client.chat.completions.create(
        model=deployment,
        max_completion_tokens=max_completion_tokens,

        # Force JSON output.
        response_format={"type": "json_object"},

        messages=[
            {
                "role": "system",
                "content": SYSTEM_PROMPT,
            },
            {
                "role": "user",
                "content": user_content,
            },
        ],
    )

    usage = response.usage

    input_tokens = (
        usage.prompt_tokens
        if usage
        else 0
    )

    output_tokens = (
        usage.completion_tokens
        if usage
        else 0
    )

    text = response.choices[0].message.content or ""

    return (
        text,
        input_tokens,
        output_tokens,
    )

# MAIN EXTRACTION FUNCTION

def extract_page(
    client: AzureOpenAI,
    deployment: str,
    page: PageData,
    running_context: dict,
) -> ExtractionResult:

    total_input_tokens = 0
    total_output_tokens = 0

    # Attempt 1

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

        rows, context_updates, data = _parse_response(text)

        return ExtractionResult(
            page_number=page.page_number,
            rows=rows,
            context_updates=context_updates,
            confidence=data.get("confidence", "medium"),
            needs_review=bool(data.get("needs_review", False)),
            review_reason=data.get("review_reason", ""),
            input_tokens=total_input_tokens,
            output_tokens=total_output_tokens,
        )

    except Exception as first_error:
        # Attempt 2
        # This is particularly useful when a dense page caused the first
        # response to exceed the output budget.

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

            rows, context_updates, data = _parse_response(text)

            return ExtractionResult(
                page_number=page.page_number,
                rows=rows,
                context_updates=context_updates,
                confidence=data.get("confidence", "medium"),
                needs_review=bool(data.get("needs_review", False)),
                review_reason=data.get("review_reason", ""),
                input_tokens=total_input_tokens,
                output_tokens=total_output_tokens,
            )

        except Exception as second_error:
            # Do not silently discard the page.
            return ExtractionResult(
                page_number=page.page_number,
                rows=[],
                context_updates={},
                confidence="low",
                needs_review=True,
                review_reason=(
                    f"extraction_failed_after_retry: "
                    f"first_attempt={first_error}; "
                    f"retry_attempt={second_error}"
                ),
                raw_error=str(second_error),
                input_tokens=total_input_tokens,
                output_tokens=total_output_tokens,
            )