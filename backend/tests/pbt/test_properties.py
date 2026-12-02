"""Property-based tests (Hypothesis) for design Correctness Properties 1,2,3,7,9,10,13."""
import datetime as dt

from hypothesis import given, settings
from hypothesis import strategies as st

from app.actions import action_key, calendar_event_id, derive_plan_actions
from app.canonical import canonical_hash
from app.dates import resolve
from app.grammar import NEGATIONS, evaluate
from app.schemas import ActionType, DraftFields
from app.seed_data import CUSTOMERS, INVOICES
from app.validation import MasterData, validate

MD = MasterData.from_lists(CUSTOMERS, INVOICES)
TODAY = dt.date(2026, 12, 2)
scalars = st.one_of(st.integers(-10**6, 10**6), st.text(max_size=8), st.booleans(), st.none())


@given(st.dictionaries(st.text(min_size=1, max_size=6), scalars, min_size=1, max_size=8), st.randoms())
def test_p1_hash_order_independent(d, rnd):
    items = list(d.items())
    rnd.shuffle(items)
    assert canonical_hash(dict(items)) == canonical_hash(d)


@given(st.dictionaries(st.text(min_size=1, max_size=6), st.integers(0, 1000), min_size=1, max_size=8), st.data())
def test_p1_hash_change_sensitive(d, data):
    k = data.draw(st.sampled_from(sorted(d)))
    changed = {**d, k: d[k] + 1}
    assert canonical_hash(changed) != canonical_hash(d)


@given(st.integers(-50, 50), st.integers(-50, 50))
def test_p2_validation_rejects_invalid_quantities(dq, gq):
    r = validate(DraftFields(customer_id="C001", invoice_id="INV-2291", delivered_qty=dq, damaged_qty=gq,
                             payment_due_text="Friday", reminder_time="09:00"), MD, TODAY, set())
    invalid = dq <= 0 or gq < 0 or dq > 12 or gq > dq
    assert bool(r.blocking) == invalid


@given(st.dates(dt.date(2026, 1, 1), dt.date(2030, 12, 31)), st.sampled_from(range(7)))
def test_p3_weekday_resolution(today, wd):
    names = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
    r = resolve(names[wd], today)
    if today.weekday() == wd:
        assert r["date"] is None and r["ambiguous"]
    else:
        assert r["date"] > today and r["date"].weekday() == wd and (r["date"] - today).days < 7


def test_p3_hero_friday():
    assert resolve("Friday", TODAY)["date"] == dt.date(2026, 12, 4)
    assert resolve("फ्राइडे", TODAY)["date"] == dt.date(2026, 12, 4)


@given(st.lists(st.sampled_from(sorted(NEGATIONS - {"?"})), min_size=1, max_size=2),
       st.lists(st.sampled_from(["haan", "yes", "confirm", "theek", "hai", "ji"]), max_size=3), st.randoms())
def test_p7_negation_never_arms(neg, aff, rnd):
    toks = neg + aff
    rnd.shuffle(toks)
    assert evaluate(" ".join(toks)).armed is False


@given(st.text(max_size=40))
@settings(max_examples=300)
def test_p7_grammar_output_is_only_arm_decision(text):
    r = evaluate(text)
    assert r.reason in {"affirmative", "negation", "ambiguous", "empty", "too_long"}
    assert r.armed == (r.reason == "affirmative")


@given(st.uuids(), st.integers(1, 1000), st.sampled_from(list(ActionType)))
def test_p9_action_keys_deterministic(u, v, at):
    assert action_key(str(u), v, at) == action_key(str(u), v, at)
    assert action_key(str(u), v, at) != action_key(str(u), v + 1, at)


@given(st.text(min_size=1, max_size=100))
def test_p10_calendar_ids_valid(seed):
    eid = calendar_event_id(seed)
    assert 5 <= len(eid) <= 1024 and set(eid) <= set("0123456789abcdefghijklmnopqrstuv")


@given(st.integers(1, 12), st.data())
def test_p13_claim_iff_damage(dq, data):
    gq = data.draw(st.integers(0, dq))
    from app.schemas import Workflow
    now = dt.datetime(2026, 12, 2, tzinfo=dt.timezone.utc)
    f = DraftFields(customer_id="C001", invoice_id="INV-2291", delivered_qty=dq, damaged_qty=gq,
                    payment_due_text="Friday", reminder_time="09:00")
    r = validate(f, MD, TODAY, set())
    wf = Workflow(workflow_id="w", owner_uid="u", fields=f, created_at=now, updated_at=now,
                  action_types=r.action_types, reminder_at=r.reminder_at, amount_minor=r.amount_minor,
                  customer_display=r.customer_display)
    claim = next(p for p in derive_plan_actions(wf) if p.action_type == ActionType.RAISE_CLAIM)
    assert claim.applicable == (gq > 0)
