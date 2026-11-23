"""Plans, credit prices and credit packs (F-055). Prices are integer paise (INR). Business sign-off pending."""

# Credits charged per unit of usage. AI calls are metered for cost but carry no extra credits.
CREDIT_RATES = {
    "document_processed": 1,  # per accepted document
    "page_processed": 1,  # per page
    "workpaper_export": 5,  # per generated workpaper version
    "ai_call": 0,
}

PLANS = {
    "trial": {"name": "Free trial", "monthly_credits": 150, "price_paise": 0, "seats": 2},
    "starter": {"name": "Starter", "monthly_credits": 1500, "price_paise": 2_999_00, "seats": 3},
    "professional": {"name": "Professional", "monthly_credits": 6000, "price_paise": 9_999_00, "seats": 10},
    "enterprise": {"name": "Enterprise", "monthly_credits": 30000, "price_paise": 39_999_00, "seats": 50},
}
DEFAULT_PLAN = "trial"

# One-off top-ups, valid for the billing period (calendar month, UTC) in which they are bought.
CREDIT_PACKS = {
    "pack_500": {"name": "500 extra credits", "credits": 500, "price_paise": 999_00},
    "pack_2000": {"name": "2,000 extra credits", "credits": 2000, "price_paise": 3_499_00},
}

# Upload pre-check: a file costs one document credit plus at least one page credit.
MIN_CREDITS_PER_FILE = CREDIT_RATES["document_processed"] + CREDIT_RATES["page_processed"]
