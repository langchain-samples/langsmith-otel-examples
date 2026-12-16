"""Synthetic clinic data for the demo. No real people, plans, or providers."""

POLICIES = {
    "cancellation": "Appointments can be cancelled or rescheduled up to 24 hours ahead at no charge. "
    "Later changes incur a $25 fee unless it is a medical emergency.",
    "new patients": "New patients should arrive 15 minutes early with photo ID and an insurance card. "
    "Intake forms can be completed online before the visit.",
    "telehealth": "Telehealth visits are available for follow-ups, medication reviews, and behavioral health. "
    "First visits for physical therapy must be in person.",
    "referrals": "Physical therapy, dermatology, and cardiology require a referral from a primary care provider "
    "for HMO plans. PPO plans do not require referrals.",
    "hours": "Clinics are open Monday to Friday 7 AM to 7 PM and Saturday 8 AM to 1 PM. Closed Sundays.",
    "parking": "Free parking is available in the garage on the north side. Validate your ticket at the front desk.",
}

COVERAGE = {
    ("silver hmo", "physical therapy"): "Covered with a referral; $30 copay per visit, up to 20 visits a year.",
    ("silver hmo", "dermatology"): "Covered with a referral; $50 specialist copay.",
    ("silver hmo", "telehealth"): "Covered; $10 copay.",
    ("gold ppo", "physical therapy"): "Covered without a referral; $20 copay, up to 30 visits a year.",
    ("gold ppo", "dermatology"): "Covered; $35 specialist copay.",
    ("gold ppo", "telehealth"): "Covered; no copay.",
}

SLOTS = {
    "primary care": {"monday": ["9:00", "14:30"], "tuesday": ["10:15"], "thursday": ["8:00", "16:00"]},
    "physical therapy": {"tuesday": ["11:00", "15:00"], "wednesday": ["9:30"], "friday": ["13:00"]},
    "dermatology": {"wednesday": ["10:00"], "friday": ["9:00", "11:30"]},
}
