# Furniture Pricelist PDF → Excel (POC)

Upload a multi-page furniture pricelist PDF and get back a filled Excel sheet
matching a fixed 19-column schema, even when info like brand name only
appears once (e.g. a cover page) rather than on every product page.

## How it works

1. **`pdf_utils.py`** — renders every PDF page to an image (for the vision
   model) and extracts raw text (cheap hint text).
2. **`extractor.py`** — sends each page image + a running "context" object
   (brand, currency, PL year, date) to a vision-capable model on Azure
   OpenAI (`gpt-4o-mini` by default). The model returns structured JSON: the
   product rows on that page, PLUS any updates to the context. If a page
   doesn't restate the brand name, the last known value is reused
   automatically.
3. **`pipeline.py`** — loops through pages sequentially (so context carries
   forward correctly), aggregates every row into a single DataFrame, and
   writes an Excel file with a second "Needs Review" sheet for anything the
   model flagged as uncertain.
4. **`app.py`** — Streamlit UI: upload PDF, optionally test on a page range
   first, watch progress, preview results, download the Excel file.

## Setup

```bash
pip install -r requirements.txt

export AZURE_OPENAI_ENDPOINT="https://<your-resource>.openai.azure.com"
export AZURE_OPENAI_API_KEY="<your-key>"
export AZURE_OPENAI_DEPLOYMENT="gpt-4o-mini"   # your deployment name, not the base model name
# optional, defaults to a JSON-mode + vision compatible version:
export AZURE_OPENAI_API_VERSION="2024-08-01-preview"

streamlit run app.py
```

In Azure AI Foundry, deploy `gpt-4o-mini` under **Models + endpoints** and
use the deployment name you chose (it doesn't have to match the base model
name) as `AZURE_OPENAI_DEPLOYMENT`. The sidebar will show a green check once
these env vars are detected.

## Recommended first run

Before pointing this at your full 100+ page PDF:

1. Check the **"Limit to a page range"** box in the sidebar and test on
   ~10-15 pages that span a few different product/layout types you know are
   in the document (e.g. the export grid style, the tessuto/pelle matrix
   style, the finish-swatch style).
2. Check the **"Needs review"** tab — this is where mis-parsed or ambiguous
   pages show up. Spot-check a handful of "high confidence" rows too, not
   just the flagged ones.
3. Once accuracy looks good on the subset, uncheck the page-range limit and
   run the full document.

## Known limitations / things to tune next

- **Cost/speed**: one vision call per page. For 100+ pages this means
  100+ API calls — expect it to take a while and to cost more than a plain
  text-based parser. A cheap optimization: use `pdf_utils.page_looks_empty_of_products`
  (or a smarter classifier) to skip pages with no extractable text before
  spending a vision call on them.
- **Model choice**: the deployment is read from `AZURE_OPENAI_DEPLOYMENT`
  (default `gpt-4o-mini`) so you can point at a different Azure deployment
  (e.g. a full `gpt-4o` or `gpt-5` deployment) without touching code —
  gpt-4o-mini is cheap/fast for iterating on the prompt, but a stronger
  vision model may parse dense technical drawings more reliably for the
  final run.
- **Layout drift**: the prompt in `extractor.py` encodes the domain
  knowledge we've built up so far (COM/tessuto/pelle, Cat.# vs Cat.letter
  grade conventions, etc). If your PDF has a layout style not covered yet,
  extend the `SYSTEM_PROMPT` with a short note about it rather than
  starting over.
- **Dimensions from drawings**: the model reads dimension lines off
  technical drawings, which is inherently less reliable than reading a
  clean table cell. Treat dimension columns as a good first draft, not
  ground truth, especially on lower `_confidence` rows.
- **No dedup logic yet**: if the same product legitimately spans multiple
  pages (continuation), rows are not currently merged/deduped — check the
  "Needs Review" sheet and the `_source_page` column if you see repeats.
