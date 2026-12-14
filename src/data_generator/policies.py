"""Fictional governance policy and SOP texts. Clearly marked as fictional; not TikTok policies."""
from __future__ import annotations

# Each policy: code, title, filename, format, effective date, list of (section heading, [paragraphs])
POLICIES = [
    {
        "code": "FP-IP-02", "title": "Counterfeit and Intellectual Property Policy", "file": "counterfeit_ip_policy.pdf", "fmt": "pdf",
        "effective": "2025-03-01", "version": "2.1",
        "sections": [
            ("1. Purpose", ["This fictional policy defines how the simulated marketplace handles counterfeit goods and intellectual property (IP) infringement. It protects buyers and rights owners and keeps listings trustworthy."]),
            ("2. Scope", ["Applies to all sellers, listings, images, shop names and product descriptions. Covers trademarks, copyrights, design rights and brand logos."]),
            ("3. Counterfeit goods", [
                "3.1 A listing is counterfeit when it offers an item that copies a protected brand's trademark or packaging without authorisation, including items described as 'replica', '1:1 copy', 'mirror quality' or 'AAA grade'.",
                "3.2 Price alone is not proof. A price below 30% of the category median for a branded item is a risk signal that requires review, not automatic removal.",
                "3.3 Sellers must keep supplier invoices or authorised-reseller certificates for branded goods for 24 months.",
            ]),
            ("4. IP infringement", [
                "4.1 Use of a brand name only to describe compatibility (e.g. 'case for Brand X phone') is allowed when the listing does not suggest affiliation.",
                "4.2 Unlicensed use of logos, characters or copyrighted images is an infringement. A verified rights-owner notice (brand_report) is sufficient evidence to remove the listing pending appeal.",
            ]),
            ("5. Enforcement", [
                "First confirmed case: listing removal. Second case within 180 days: product restriction and fund hold. Third case or any critical case involving organised counterfeiting: temporary suspension, escalated to permanent ban after review.",
                "All suspensions and bans require human approval (see Enforcement Ladder SOP FP-ENF-09).",
            ]),
            ("6. Appeals", ["Sellers may appeal within 30 days with invoices, licences or authorisation letters. Appeals are reviewed by a different reviewer than the original decision maker."]),
        ],
    },
    {
        "code": "FP-PROH-01", "title": "Prohibited Items Policy", "file": "prohibited_items_policy.docx", "fmt": "docx",
        "effective": "2025-01-15", "version": "3.0",
        "sections": [
            ("1. Purpose", ["Lists items that may never be sold on the simulated marketplace, in any market."]),
            ("2. Prohibited items", [
                "Weapons and weapon parts; explosives and fireworks; illegal drugs and drug paraphernalia; prescription-only medicines; counterfeit currency; live animals and protected wildlife products; hazardous chemicals; recalled products; stolen goods.",
                "Medicines or supplements described as 'no prescription needed' for prescription-only substances are prohibited.",
            ]),
            ("3. Market-specific items", ["Some items are restricted, not prohibited, and are governed by FP-CAT-08 (Restricted Categories). When a market rule is stricter, the stricter rule applies."]),
            ("4. Severity", ["Weapons, drugs and prescription-only medicines are always 'critical'. Other prohibited items start at 'high'."]),
            ("5. Enforcement", ["Critical: immediate listing removal and temporary suspension pending investigation (human approval required). High: listing removal and warning. Repeat within 90 days: fund hold."]),
        ],
    },
    {
        "code": "FP-LIST-03", "title": "Listing Accuracy and Product Claims Policy", "file": "listing_accuracy_policy.pdf", "fmt": "pdf",
        "effective": "2025-02-01", "version": "1.4",
        "sections": [
            ("1. Purpose", ["Listings must describe the product truthfully. Buyers rely on titles, descriptions and images to make decisions."]),
            ("2. Misleading descriptions", [
                "2.1 A description is misleading when it states a material fact that is false or cannot be supported, such as wrong size, wrong material or fake certification marks.",
                "2.2 Marks such as 'FDA approved', 'BPOM registered' or 'clinically proven' require a certificate number on request.",
            ]),
            ("3. Health and beauty claims", [
                "3.1 Cosmetics and supplements may not claim to cure, treat or prevent disease.",
                "3.2 Weight-loss and whitening claims with a time promise (e.g. 'lose 10kg in 7 days', '100% whitening overnight') are not allowed.",
            ]),
            ("4. Severity", ["Usually 'low' or 'medium'. Health claims that may cause harm are 'high'."]),
            ("5. Amendment", ["Section 3 is amended by POL-2026-10 (see policy_update_2026.txt), effective 15 October 2026."]),
        ],
    },
    {
        "code": "FP-INT", "title": "Marketplace Integrity Policy (Pricing, Reviews, Transactions)", "file": "marketplace_integrity_policy.html", "fmt": "html",
        "effective": "2025-04-01", "version": "1.2",
        "sections": [
            ("FP-PRICE-04 Price manipulation", [
                "s1.1 Raising the reference price shortly before a campaign to show an inflated discount is not allowed.",
                "s1.3 Orders at a value far above the listing price, or repeated self-purchases to inflate sales, are treated as price manipulation.",
            ]),
            ("FP-REV-05 Review integrity", [
                "s2.1 Sellers may not buy, swap or incentivise reviews.",
                "s2.4 Clusters of 5-star reviews from new accounts within 48 hours, or reviews from accounts linked to the seller, are fake-review signals.",
            ]),
            ("FP-TXN-06 Transaction integrity", [
                "s3 Transaction fraud includes fake orders, card testing, collusive refunds and chargeback abuse. Signals: daily transaction velocity far above the seller's normal level, refund rate above 25%, chargeback rate above 8%.",
                "s5.1 Asking buyers to pay or communicate outside the platform (phone numbers, messaging apps, bank transfer details in listings or chats) is an off-platform transaction violation.",
            ]),
            ("Enforcement", ["Fraud signals alone trigger investigation, not punishment. Confirmed organised fraud (fraud rings) is critical and leads to fund hold and suspension; permanent ban needs a second human approver."]),
        ],
    },
    {
        "code": "FP-SAFE-07", "title": "Product Safety Policy", "file": "product_safety_policy.docx", "fmt": "docx",
        "effective": "2025-05-01", "version": "1.0",
        "sections": [
            ("1. Scope", ["Electrical goods, children's products, cosmetics, food, and car accessories."]),
            ("2. Requirements", ["s1 Products must meet the safety standard of the destination market. Electrical items need a certification mark; toys for under-3s must not contain small parts; food must show expiry dates."]),
            ("3. Recalls", ["When a recall is published, all matching listings are removed within 24 hours. Sellers must not relist recalled batches."]),
            ("4. Severity", ["Products that may cause injury are 'high'; products already linked to injuries are 'critical'."]),
        ],
    },
    {
        "code": "FP-CAT-08", "title": "Restricted Categories Policy", "file": "restricted_categories_policy.txt", "fmt": "txt",
        "effective": "2025-01-15", "version": "2.0",
        "sections": [
            ("1. Restricted categories", ["Health & Supplements, Mother & Baby formula, medical devices, alcohol (where legal), and second-hand electronics require category qualification before listing."]),
            ("2. Qualification (s2.2)", ["Sellers submit licences or distributor letters. Listing in a restricted category without qualification is a 'restricted_category' violation, usually 'low' or 'medium'."]),
            ("3. Automation note", ["Bulk upload tools sometimes map products to the wrong category. Reviewers should check the category mapping before confirming a violation."]),
        ],
    },
]

SOPS = [
    {
        "code": "SOP-MOD-01", "title": "Moderation Guidelines for Listing Reviewers", "file": "moderation_guidelines.pdf", "fmt": "pdf",
        "effective": "2025-06-01", "version": "4.2",
        "sections": [
            ("1. Review order", ["Work the queue by severity (critical, high, medium, low), then by age. Critical cases must be picked up within 1 hour."]),
            ("2. Evidence standard", ["Confirm a violation only when the listing text, images or transaction data clearly support it. Keyword matches alone are not enough for 'misleading_description'; read the full sentence in context."]),
            ("3. False positives", ["Dismiss automated flags that do not hold up. Record the reason code so the rule or model owner can tune it. Dismissals are not failures; they are feedback."]),
            ("4. Escalation", ["Escalate to Seller Risk when a case suggests organised activity (linked accounts, shared devices, identical listings across shops)."]),
            ("5. Quality", ["5% of decisions are re-reviewed weekly. Reviewer accuracy below 90% triggers coaching."]),
        ],
    },
    {
        "code": "FP-ENF-09", "title": "Enforcement Ladder SOP", "file": "enforcement_ladder_sop.docx", "fmt": "docx",
        "effective": "2025-03-01", "version": "1.3",
        "sections": [
            ("1. Ladder", ["warning -> listing_removal -> product_restriction -> fund_hold -> temporary_suspension -> permanent_ban."]),
            ("2. Selecting the step", ["Start from the severity of the confirmed violation, then move one step up when the seller has 4 or more prior confirmed actions, and another step at 10 or more."]),
            ("3. Human approval", ["fund_hold, temporary_suspension and permanent_ban always need a human approver. AI or rules may recommend these actions but never execute them."]),
            ("4. Reversal", ["When an appeal is overturned, the action is reversed within 24 hours and the listing or funds are restored."]),
        ],
    },
    {
        "code": "SOP-APL-02", "title": "Appeals Handling SOP", "file": "appeals_handling_sop.html", "fmt": "html",
        "effective": "2025-03-01", "version": "2.0",
        "sections": [
            ("1. Intake", ["Appeals arrive by the seller centre form or by email to the Appeals Desk. Each appeal must reference an enforcement ID."]),
            ("2. Target time", ["Resolve within 5 business days. Fund holds and suspensions are prioritised."]),
            ("3. Independence", ["The reviewer must not be the person who made the original decision."]),
            ("4. Outcomes", ["upheld, partially_overturned, overturned. Record the evidence used. Overturned decisions are sent to the original detection source owner as feedback."]),
        ],
    },
    {
        "code": "SOP-INV-03", "title": "Investigation SLA SOP", "file": "investigation_sla_sop.txt", "fmt": "txt",
        "effective": "2025-01-01", "version": "1.1",
        "sections": [
            ("1. SLA targets (hours of active case work)", ["critical: 24, high: 48, medium: 72, low: 120."]),
            ("2. Clock", ["The SLA clock starts when the case is opened by an investigator and stops when the outcome is recorded."]),
            ("3. Backlog rule", ["When open cases older than their SLA exceed 10% of open cases, the team lead must request overflow support from Product Compliance."]),
        ],
    },
]

POLICY_UPDATE_2026 = """{banner}

POLICY UPDATE POL-2026-10  (amends FP-LIST-03 section 3)
Effective: 15 October 2026
Owner: Product Compliance (fictional)

Summary
- Health and beauty listings are now scanned by a new claim-keyword rule ("claims-rule-v3") in the rule engine.
- The rule flags words such as: whitening, slimming, cure, detox, anti-aging, miracle, instant, guaranteed, clinically.
- A flag creates a 'misleading_description' violation with detection_source = rule_engine.

Why
- Buyer complaints about unsupported health claims rose in Q3 2026 (fictional figure: +18% quarter on quarter).

Known limitations (added 2 Nov 2026 after reviewer feedback)
- The rule matches single keywords without context. Listings saying "no whitening agents" or "not a cure" are flagged.
- Reviewers must read the full sentence before confirming (see SOP-MOD-01 section 2).
- Expected effect: more flags in Beauty & Personal Care and Health & Supplements, and a higher dismissal and appeal-overturn rate until the rule is tuned.

Planned change
- claims-rule-v3.1 with phrase context and an allowlist is planned for January 2027.
"""
