import os
import tempfile
import time
import pandas as pd
import streamlit as st
from dotenv import load_dotenv
from pipeline import run_pipeline, write_excel
from schema import FULL_COLUMNS

load_dotenv()  
st.set_page_config(page_title="Pricelist PDF → Excel", layout="wide")

st.title("Furniture Pricelist PDF → Excel")
st.caption(
    "Upload a multi-page pricelist PDF. The pipeline reads each page with a "
    "vision model, carries forward context (brand, currency, PL year) across "
    "pages where it isn't repeated, and produces a filled Excel sheet."
)

AZURE_ENDPOINT = os.getenv("AZURE_OPENAI_ENDPOINT", "")
AZURE_API_KEY = os.getenv("AZURE_OPENAI_API_KEY", "")
AZURE_DEPLOYMENT = os.getenv("AZURE_OPENAI_DEPLOYMENT", "")
azure_configured = bool(AZURE_ENDPOINT and AZURE_API_KEY)

with st.sidebar:
    st.header("Settings")
    if azure_configured:
        st.success(f"Azure OpenAI configured\nDeployment: `{AZURE_DEPLOYMENT}`")
    else:
        st.error(
            "Azure OpenAI not configured. Set these environment variables "
            "before launching Streamlit:\n\n"
            "- `AZURE_OPENAI_ENDPOINT`\n"
            "- `AZURE_OPENAI_API_KEY`\n"
            "- `AZURE_OPENAI_DEPLOYMENT` (defaults to `gpt-4o-mini`)"
        )
    dpi = st.slider("Render DPI (higher = clearer but slower)", 100, 300, 150, step=25)

    st.divider()
    st.subheader("Test on a subset first")
    use_subset = st.checkbox("Limit to a page range", value=True)
    page_start, page_end = st.slider(
        "Page range (1-indexed)", 1, 200, (1, 10), disabled=not use_subset
    )

uploaded = st.file_uploader("Upload pricelist PDF", type=["pdf"])

if uploaded is not None:
    st.success(f"Loaded: {uploaded.name} ({uploaded.size / 1024:.0f} KB)")

    run_clicked = st.button("Run extraction", type="primary", disabled=not azure_configured)
    if not azure_configured:
        st.warning("Set the Azure OpenAI environment variables before running extraction.")

    if run_clicked:
        with tempfile.NamedTemporaryFile(delete=False, suffix=".pdf") as tmp:
            tmp.write(uploaded.read())
            tmp_path = tmp.name

        page_range = range(page_start, page_end + 1) if use_subset else None

        progress_bar = st.progress(0.0)
        status = st.empty()
        token_status = st.empty()
        start_time = time.time()

        def _progress(idx, total, page, usage):
            progress_bar.progress(idx / total)
            status.text(
                f"Processing page {page.page_number} ({idx}/{total}) — "
                f"{time.time() - start_time:.0f}s elapsed"
            )
            token_status.text(
                f"Tokens so far — input: {usage.input_tokens:,} | "
                f"output: {usage.output_tokens:,} | total: {usage.total_tokens:,}"
            )

        with st.spinner("Running extraction..."):
            df, usage = run_pipeline(
                pdf_path=tmp_path,
                dpi=dpi,
                page_range=page_range,
                progress_callback=_progress,
            )

        os.unlink(tmp_path)
        status.text(f"Done in {time.time() - start_time:.0f}s.")

        st.session_state["result_df"] = df
        st.session_state["token_usage"] = usage

if "result_df" in st.session_state:
    df = st.session_state["result_df"]

    st.divider()
    n_products = len(df)
    n_review = int(df["_needs_review"].sum()) if "_needs_review" in df else 0
    col1, col2, col3 = st.columns(3)
    col1.metric("Rows extracted", n_products)
    col2.metric("Flagged for review", n_review)
    col3.metric("Pages covered", df["_source_page"].nunique() if n_products else 0)

    usage = st.session_state.get("token_usage")
    if usage is not None:
        st.caption("Token usage (this run)")
        tcol1, tcol2, tcol3 = st.columns(3)
        tcol1.metric("Input tokens", f"{usage.input_tokens:,}")
        tcol2.metric("Output tokens", f"{usage.output_tokens:,}")
        tcol3.metric("Total tokens", f"{usage.total_tokens:,}")

    tab1, tab2 = st.tabs(["All products", "Needs review"])
    with tab1:
        st.dataframe(df, use_container_width=True, height=500)
    with tab2:
        review_df = df[df["_needs_review"] == True] if n_products else df  # noqa: E712
        if review_df.empty:
            st.info("Nothing flagged — but always spot-check a sample regardless.")
        else:
            st.dataframe(review_df, use_container_width=True, height=400)

    out_path = os.path.join(tempfile.gettempdir(), "pricelist_extract.xlsx")
    write_excel(df, out_path)
    with open(out_path, "rb") as f:
        st.download_button(
            "Download Excel",
            data=f.read(),
            file_name="pricelist_extract.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
else:
    st.info("Upload a PDF and click **Run extraction** to get started.")
