"""Synthetic master data. Example values only; no real customers or payments."""
from __future__ import annotations

CUSTOMERS = [
    {"customer_id": "C001", "name": "Sharma Traders", "city": "Jodhpur (synthetic)",
     "aliases": ["sharma traders", "sharma trader", "sharma", "शर्मा ट्रेडर्स", "शर्मा"]},
    {"customer_id": "C002", "name": "Mehta Stores", "city": "Jaipur (synthetic)",
     "aliases": ["mehta stores", "mehta store", "mehta", "मेहता स्टोर्स", "मेहता"]},
]

INVOICES = [
    {"invoice_id": "INV-2291", "customer_id": "C001", "cartons": 12, "amount_minor": 1_200_000,
     "currency": "INR", "status": "OPEN", "note": "example outstanding amount, synthetic"},
    {"invoice_id": "INV-2305", "customer_id": "C001", "cartons": 8, "amount_minor": 640_000,
     "currency": "INR", "status": "OPEN", "note": "second open C001 invoice so the agent must ask which"},
    {"invoice_id": "INV-3310", "customer_id": "C002", "cartons": 20, "amount_minor": 2_500_000,
     "currency": "INR", "status": "OPEN", "note": "for mismatch negative tests"},
    {"invoice_id": "INV-2418", "customer_id": "C001", "cartons": 15, "amount_minor": 1_350_000,
     "currency": "INR", "status": "OPEN", "note": "reserved for the final recorded voice demo; never used in tests"},
    {"invoice_id": "INV-2420", "customer_id": "C001", "cartons": 10, "amount_minor": 900_000,
     "currency": "INR", "status": "OPEN", "note": "reserved for the Gemini Enterprise same-workflow demo"},
    {"invoice_id": "INV-3315", "customer_id": "C002", "cartons": 6, "amount_minor": 480_000,
     "currency": "INR", "status": "OPEN", "note": "consumed by the unapproved Enterprise negative-test draft"},
    # Fresh synthetic invoices for owner practice and manual-vs-voice benchmark pairs (one per trial).
    {"invoice_id": "INV-3320", "customer_id": "C002", "cartons": 8, "amount_minor": 640_000,
     "currency": "INR", "status": "OPEN", "note": "practice"},
    {"invoice_id": "INV-3321", "customer_id": "C002", "cartons": 12, "amount_minor": 960_000,
     "currency": "INR", "status": "OPEN", "note": "benchmark pair 1"},
    {"invoice_id": "INV-3322", "customer_id": "C002", "cartons": 12, "amount_minor": 960_000,
     "currency": "INR", "status": "OPEN", "note": "benchmark pair 2"},
    {"invoice_id": "INV-3323", "customer_id": "C002", "cartons": 12, "amount_minor": 960_000,
     "currency": "INR", "status": "OPEN", "note": "benchmark pair 3"},
]

VOCABULARY = ["Sharma Traders", "Mehta Stores", "INV-2291", "INV-2305", "INV-2418", "INV-2420", "INV-3310", "INV-3315", "FieldVoice",
              "cartons"]
