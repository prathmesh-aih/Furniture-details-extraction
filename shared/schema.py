from dataclasses import dataclass, field
from typing import Dict, Any

# The exact column headers from client Excel template: Int.Pricing.Template..xlsx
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
    "List Price ",  # Note exact header from template has trailing space
    "Other Material (Comments)",
    "Special Feature",
    "Additional Price",
    "CBM",
    "Product Weight (Kg)",
    "PL Year",
    "Date",
]

# Standard key map to handle normalized lookup without trailing space issues
COLUMN_KEY_MAP = {col.strip(): col for col in COLUMNS}

# Fields that represent "running context" across pages
CONTEXT_FIELDS = [
    "Brand Name",
    "Currency",
    "PL Year",
    "Date",
]

# Additional metadata columns appended during processing
META_COLUMNS = [
    "_source_page",
    "_confidence",
    "_needs_review",
    "_review_reason",
]

# Combine all columns including metadata for internal DataFrames
FULL_COLUMNS = COLUMNS + META_COLUMNS


@dataclass
class ActiveProductState:
    """Carries forward active product context when a product spans across page boundaries."""
    brand_name: str = ""
    currency: str = ""
    pl_year: str = ""
    date: str = ""
    active_product_name: str = ""
    active_product_code: str = ""
    active_dimensions: Dict[str, str] = field(default_factory=dict)
    active_furniture_type: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "Brand Name": self.brand_name,
            "Currency": self.currency,
            "PL Year": self.pl_year,
            "Date": self.date,
            "active_product_name": self.active_product_name,
            "active_product_code": self.active_product_code,
            "active_dimensions": self.active_dimensions,
            "active_furniture_type": self.active_furniture_type,
        }
