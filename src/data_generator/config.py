"""Generation settings. All values are fictional portfolio-simulation assumptions."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

FICTIONAL_BANNER = (
    "FICTIONAL DOCUMENT - independent portfolio simulation. Synthetic data only. "
    "Not a TikTok policy, process or dataset."
)


@dataclass(frozen=True)
class GeneratorConfig:
    seed: int = 20261213
    scale: float = 1.0
    # Simulation calendar
    as_of: date = date(2026, 12, 12)
    seller_reg_start: date = date(2022, 1, 1)
    seller_reg_end: date = date(2026, 10, 31)
    activity_start: date = date(2025, 1, 1)
    # Target record counts at scale 1.0 (total = 390,000)
    targets: dict[str, int] = field(
        default_factory=lambda: {
            "sellers": 10_000,
            "products": 50_000,
            "transactions": 200_000,
            "violations": 30_000,
            "investigations": 25_000,
            "enforcement": 20_000,
            "appeals": 5_000,
            "operational_events": 50_000,
        }
    )
    # Latent seller archetypes (hidden ground truth, written only to the hold-out label file)
    archetype_mix: dict[str, float] = field(
        default_factory=lambda: {
            "normal": 0.82,
            "risky": 0.12,
            "fraud_ring": 0.03,
            "repeat_offender": 0.03,
        }
    )
    # Noise rates applied by writers
    duplicate_rate: float = 0.012
    missing_rate: float = 0.02
    bad_date_rate: float = 0.004
    orphan_rate: float = 0.002

    def n(self, entity: str) -> int:
        return max(1, int(round(self.targets[entity] * self.scale)))


# Domain vocab (fictional) -------------------------------------------------
LOCATIONS = {
    "Indonesia": ["Jakarta", "Surabaya", "Bandung", "Medan", "Semarang", "Makassar", "Yogyakarta", "Denpasar"],
    "Malaysia": ["Kuala Lumpur", "Penang", "Johor Bahru", "Kota Kinabalu"],
    "Thailand": ["Bangkok", "Chiang Mai", "Phuket"],
    "Vietnam": ["Ho Chi Minh City", "Hanoi", "Da Nang"],
    "Philippines": ["Manila", "Cebu", "Davao"],
    "Singapore": ["Singapore"],
}
COUNTRY_WEIGHTS = {"Indonesia": 0.45, "Malaysia": 0.14, "Thailand": 0.13, "Vietnam": 0.13, "Philippines": 0.11, "Singapore": 0.04}

CATEGORIES = [
    "Fashion", "Beauty & Personal Care", "Electronics", "Home & Living", "Health & Supplements",
    "Food & Beverage", "Toys & Hobbies", "Sports & Outdoor", "Mother & Baby", "Automotive",
]
CATEGORY_WEIGHTS = [0.22, 0.17, 0.12, 0.12, 0.07, 0.08, 0.06, 0.07, 0.05, 0.04]
CATEGORY_PRICE = {  # (median USD, sigma)
    "Fashion": (18, 0.6), "Beauty & Personal Care": (14, 0.6), "Electronics": (55, 0.9),
    "Home & Living": (22, 0.7), "Health & Supplements": (20, 0.6), "Food & Beverage": (8, 0.5),
    "Toys & Hobbies": (16, 0.7), "Sports & Outdoor": (28, 0.7), "Mother & Baby": (19, 0.6), "Automotive": (35, 0.8),
}
PRODUCT_NOUNS = {
    "Fashion": ["Oversized Hoodie", "Linen Shirt", "Denim Jacket", "Pleated Skirt", "Sneakers", "Hijab Scarf", "Tote Bag", "Cargo Pants"],
    "Beauty & Personal Care": ["Serum", "Sunscreen SPF50", "Lip Tint", "Face Wash", "Whitening Cream", "Hair Oil", "Cushion Foundation"],
    "Electronics": ["Wireless Earbuds", "Power Bank 20000mAh", "Smart Watch", "Phone Case", "USB-C Charger", "Bluetooth Speaker"],
    "Home & Living": ["Storage Box", "Bed Sheet Set", "Air Fryer Liner", "LED Desk Lamp", "Kitchen Knife Set", "Throw Pillow"],
    "Health & Supplements": ["Vitamin C 1000mg", "Collagen Drink", "Herbal Slimming Tea", "Protein Powder", "Fish Oil Capsules"],
    "Food & Beverage": ["Instant Noodles Pack", "Chili Sauce", "Coffee Beans", "Dried Mango", "Matcha Powder"],
    "Toys & Hobbies": ["Building Blocks", "RC Car", "Plush Toy", "Puzzle 1000pcs", "Action Figure"],
    "Sports & Outdoor": ["Yoga Mat", "Running Shoes", "Dumbbell Set", "Camping Tent", "Cycling Gloves"],
    "Mother & Baby": ["Baby Wipes", "Feeding Bottle", "Diaper Pack", "Baby Carrier", "Teether"],
    "Automotive": ["Dash Cam", "Car Phone Holder", "Seat Cover", "Tire Inflator", "Car Perfume"],
}
ADJECTIVES = ["Premium", "Classic", "Ultra", "Eco", "Compact", "Deluxe", "Basic", "Pro", "Soft", "Original"]
RISKY_PHRASES = [
    "replica of famous brand", "1:1 copy", "miracle cure", "lose 10kg in 7 days", "100% whitening overnight",
    "no prescription needed", "contact me on WhatsApp for discount", "bulk resale unbranded original", "FDA approved*",
]
SAFE_PHRASES = [
    "high quality material", "fast shipping from local warehouse", "official store warranty", "easy to use",
    "suitable for daily use", "lightweight and durable", "BPOM registered", "ready stock",
]

VIOLATION_TYPES = [
    "counterfeit", "prohibited_item", "misleading_description", "price_manipulation", "fake_reviews",
    "transaction_fraud", "ip_infringement", "unsafe_product", "restricted_category", "off_platform_transaction",
]
DETECTION_SOURCES = ["ml_model", "rule_engine", "user_report", "manual_review", "brand_report"]
SEVERITIES = ["low", "medium", "high", "critical"]
SLA_HOURS = {"low": 120, "medium": 72, "high": 48, "critical": 24}

ENFORCEMENT_LADDER = ["warning", "listing_removal", "product_restriction", "fund_hold", "temporary_suspension", "permanent_ban"]

TEAMS = ["Trust & Safety Ops", "Seller Risk", "Product Compliance", "Appeals Desk", "Data Ops", "Automation CoE"]
PROCESSES = {
    "listing_review": ("Product Compliance", 25),
    "seller_verification": ("Seller Risk", 40),
    "violation_triage": ("Trust & Safety Ops", 18),
    "investigation_case_work": ("Trust & Safety Ops", 95),
    "enforcement_execution": ("Seller Risk", 15),
    "appeal_review": ("Appeals Desk", 60),
    "report_generation": ("Data Ops", 30),
    "data_sync": ("Data Ops", 8),
}
PROCESS_SLA_MIN = {
    "listing_review": 60, "seller_verification": 120, "violation_triage": 45, "investigation_case_work": 240,
    "enforcement_execution": 30, "appeal_review": 180, "report_generation": 90, "data_sync": 20,
}
ERROR_TYPES = ["data_mismatch", "timeout", "missing_document", "system_error", "manual_rework", "duplicate_case"]
