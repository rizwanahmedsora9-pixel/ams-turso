---
title: BRD and Business Rules
doc_version: 1.0.3
last_updated: 2026-12-22
owner: UNVERIFIED
status: living
update_triggers: business rule/pricing/policy change
---

# 02 · BRD & Business Rules (extracted from code)

Rules are extracted from code and policy docs; each carries evidence. IDs BR-xxx are
referenced by [05_SRS](05_SRS_FUNCTIONAL_AND_NFR.md) and [REQUIREMENTS_TRACEABILITY](REQUIREMENTS_TRACEABILITY.md).

## 1. Business context

Single-store building-materials trader (cement, steel, etc.) selling retail/wholesale
with bookings (advance orders), credit terms (pending bills) and cash sales; purchasing
via GRN lots with landed costs (freight/loading); delivery via drivers with rents.
Money flows through cash/bank accounts with daily reconciliation. `INFERRED` from
feature set; company defaults in `models/core.py:106–110`.

## 2. Rules (code-extracted)

| ID | Rule | Evidence |
|----|------|----------|
| BR-001 | **Backdated edits**: only users flagged `restrict_backdated_edit` are limited; window = `AMS_BACKDATE_DAYS` (90) unless `AMS_BACKDATE_LIMIT=0`; admins/root never restricted; allowed overrides are audited with optional reason | `app/services/edit_policy.py`, `EDIT_POLICY.md` |
| BR-002 | **Still blocked on purpose** (integrity): GRN lot cannot shrink below qty sold; cannot lower a GRN expense below amount already paid; no service lines on GRNs; duplicate manual bill numbers refused; refund cannot exceed account balance | `EDIT_POLICY.md` §"Still blocked" |
| BR-003 | **Cash sales**: shortfall allowed — saved with unpaid remainder shown (previously hard-blocked) | `EDIT_POLICY.md` row |
| BR-004 | **Account auto-pick**: if no account selected for a payment, auto-pick the only/lowest-id active account of the expected kind; fail only when none exists (`AMS_AUTO_PICK_ACCOUNT=1`) | `EDIT_POLICY.md` |
| BR-005 | **Booking FIFO**: fulfil earliest `Booking.date_posted` first, tie-break `Booking.id`, `BookingItem.id`; a delivery spanning rates shows per-booking qty+rate; booked rate ≠ GRN cost | `BOOKING_FIFO_RATE_AND_RETURNS_PLAN.md` §1; partial impl `sales_core.py::_allocate_booking_quantities_for_sale_item` |
| BR-006 | **Booking rate lock (decided, not yet enforced)**: block rate change once any qty delivered | `BOOKING_FIFO…PLAN.md` §3.4 |
| BR-007 | **Cancellation**: only remaining booked quantity is cancellable; booked returns credit the pool without deleting active sale allocations. Cancels reduce `BookingItem.qty`, record `cancelled_qty`, and retain the lot; revert restores that lot and decrements `cancelled_qty` (never double-subtract) | `booking_cancel_plan.py`, `booking_cancel.py`, `BOOKING_FIFO…PLAN.md` §2A |
| BR-008 | **GRN landed cost**: charges (freight/loading/other) capitalised to items via allocation basis; editing a consumed lot re-costs consuming sales | `grn_costing.py`, `grn_edit.py`, migrations 0003–0005 |
| BR-009 | **Expense cash-basis policy** stated on `/system_report` (audit finding AMS-2026-1119-06) | `CHANGELOG_AMSV6.md` |
| BR-010 | **Zero-discount bills** settled at counter (`amount=0`) are legitimately paid without a receipt — excluded from paid-without-receipt audit | `CHANGELOG_AMSV6.md` AMS-2026-1119-01 |
| BR-011 | **Void, not delete**: money rows void with reason; derived state rebuilt (`void_rebuild`) | `models/*`, `app/services/void_rebuild.py` |
| BR-012 | **Day lock**: after cash-day lock, positions are frozen; differences resolved explicitly (`cash_day_difference.status` flow: open→resolved→posted) | `models/cash.py:481`, `reports/cash.py:1391` |
| BR-013 | **Negative stock** disallowed globally unless `settings.allow_global_negative_stock` | `models/core.py:116` |
| BR-014 | **Permissions default-deny for new `can_*` flags** (`USER_PERMISSION_DEFAULTS`), legacy column fallbacks mapped | `app/services/permissions.py:89–109`, `constants.py` |
| BR-015 | **Read-only accounts** may view everything but mutate nothing | `models/core.py:96`, `hooks.py:476` |
| BR-016 | **Wipe classification**: unknown tables abort full wipe (BUSINESS/PRESERVED/TRACKING) | `app/services/full_wipe.py` |
| BR-017 | **Urdu bilingual output** optional per receipt (English/Urdu filters, no mixing) | `app/__init__.py:122–127`, `bilingual.py` |
| BR-018 | **Bill numbering**: `bill_counter` per namespace; manual numbers also accepted; collisions surfaced at `/bill_collision_resolution` | `models/sales.py:194`, `bill_verify.py` |
| BR-019 | **Tracking modules never touch business DB**; backups merge, restores split | `app/services/tracking_db.py`, `app/__init__.py:78–92` |
| BR-020 | **Login lock**: 5 failed attempts / 15 min per (IP, username) locks 15 min | `app/services/login_throttle.py:24–26` |
| BR-021 | **Payment promise typed offline** (offline-sync add-on): only an admin can add it (as in the normal form); the due time is judged against the moment it was typed on the device, so a promise that reaches the server after its due time is **accepted and shown overdue** (the normal form refuses a past time); a promise that was already late when typed is refused with a reason; a repeat send never adds a second promise | `blueprints/offline_sync/handlers/payment_promise.py`, ADR-0008 |
| BR-022 | **Amount of an offline payment promise:** read from typed text as whole paisa (`1250.50`, `1,250.50`, `1 250.50` and `1,25,000` are accepted; a comma or a space anywhere else is refused, never guessed); at least Rs 0.01 and at most **Rs 9,999,999,999,999.99** (`10**15 - 1` paisa). The ERP stores money in a floating-point column that is exact only up to 15 digits, so a larger amount could silently lose a paisa; it is refused with "The amount is too large (the most is Rs 9,999,999,999,999.99)." The browser form and the server apply the same rule (a generated cross-check runs both) | `blueprints/offline_sync/handlers/payment_promise.py`, `static/offline-kinds.js`, `tests/test_offline_sync_js_contract.py` |

## 3. Pricing & discount mechanics (VERIFIED structure; `INFERRED` intent)

- Items store `price_at_time` at save — historical rates are **not versioned**;
  P&L reads *current* booking-item rates for bookings (`BOOKING_FIFO…PLAN.md` §2).
- Discounts: per-item (`discount`, `discount_kind`, `discount_reason`) and header-level
  on booking/payment/waive_off.
- Waive-off settles a receivable with discount instead of cash (`waive.py`).

## 4. State machines (summary)

```mermaid
stateDiagram-v2
    [*] --> draft: hold sale
    draft --> active: resume + save
    active --> void: void_transaction
    void --> active: unvoid/restore (admin)
    [*] --> open: pending_bill created
    open --> paid: is_paid + receipt
    open --> waived: waive_off
    open --> void: void
    [*] --> diff_open: daily recon difference
    diff_open --> resolved: resolve route
    resolved --> posted: posted_out/in_tx_id
```

Evidence: `direct_sale_draft` payload flow; `pending_bill.is_paid/is_void`;
`cash_day_difference` status/posting columns (`models/cash.py:481–498`).

## Change History (append-only)

| Date | Change | By | Related CHANGELOG entry |
|------|--------|----|-------------------------|
| 2026-12-10 | 20 business rules extracted from code + policy docs | AI agent (Arena) | CHG-0001 |
| 2026-12-16 | Clarified return-aware cancellation and exact-lot revert (BR-007) | AI agent (Arena) | CHG-0010 |
| 2026-12-22 | Added BR-021 (payment promise typed offline: late arrival is accepted and shown overdue) | AI agent (Arena) | CHG-0021 |
| 2026-12-22 | Added BR-022 (amount rule of an offline payment promise, largest Rs 9,999,999,999,999.99) | AI agent (Arena) | CHG-0023 |
