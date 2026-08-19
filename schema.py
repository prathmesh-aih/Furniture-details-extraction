# The exact column order you use in Excel.
COLUMNS = [
    "Brand Name",
    "Product Name on pricelist",
    "Furniture Type",
    "Product Code",
    "Length (cm)",
    "Breadth (cm)",
    "Height (cm)",
    "Seat Height",
    "Upholstery",
    "Finish",
    "Finish Code",
    "Currency",
    "List Price",
    "Other Material (Comments)",
    "Special Feature",
    "Additional Price",
    "CBM",
    "Product Weight (Kg)",
    "PL Year",
    "Date",
]

# Fields that represent "running context" — i.e. info that often appears
CONTEXT_FIELDS = [
    "Brand Name",
    "Currency",
    "PL Year",
    "Date",
]

# Additional metadata
META_COLUMNS = [
    "_source_page",
    "_confidence",
    "_needs_review",
    "_review_reason",
]

# Combine all columns
FULL_COLUMNS = COLUMNS
