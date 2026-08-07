"""Matcher tests — the false-positive cases are the ones that matter.

Terms are lower-cased here exactly as config.load() would lower-case them.
"""
from pennywise.config import MatchRule
from pennywise.watcher import (
    is_product_redirect,
    is_target,
    parse_pdp,
    state_key,
    stock_state,
)

PENNYWISE = MatchRule(
    name_all=["animatronic"],
    name_any=["pennywise"],
    license_any=["pennywise", "it"],
)

ART = MatchRule(
    name_all=["animatronic"],
    name_any=["art the clown"],
    license_any=["terrifier"],
)


def p(name, license_=""):
    return {"name": name, "license_display_name": license_}


# --- Pennywise target -------------------------------------------------------

def test_pennywise_by_name():
    assert is_target(p("6 Ft Pennywise Animatronic"), PENNYWISE)


def test_pennywise_by_license_it():
    # Name lacks "pennywise" but license is "It" — should match.
    assert is_target(p("6 Ft Dancing Clown Animatronic", "It"), PENNYWISE)


def test_sitting_scarecrow_is_not_pennywise():
    # The crux: "Sitting" contains the substring "it", but "it" is restricted
    # to the license field, so this must NOT match.
    assert not is_target(p("Sitting Scarecrow Animatronic"), PENNYWISE)


def test_pennywise_requires_animatronic():
    assert not is_target(p("Pennywise Mask", "It"), PENNYWISE)


# --- Art the Clown target (live positive control) ---------------------------

def test_art_the_clown_matches():
    assert is_target(
        p("6 Ft 2 In Art the Clown Animatronic - Terrifier", "Terrifier"), ART
    )


def test_smart_witch_is_not_art():
    # "Smart" contains "art" — but we match the phrase "art the clown", so no.
    assert not is_target(p("Smart Witch Animatronic"), ART)


def test_art_does_not_match_pennywise_target():
    assert not is_target(
        p("6 Ft 2 In Art the Clown Animatronic - Terrifier", "Terrifier"), PENNYWISE
    )


# --- Product-page redirect path (high-confidence single match) --------------

# Minimal stand-in for a Spirit PDP: the dataStore global + a <title>.
PDP_HTML = """
<html><head><title>5 Ft 8 In Valak Animatronic - The Nun - Spirithalloween.com</title></head>
<body><script>
  dataStore = {"page":{"pageType":"product"},"pageData":{
    "title":"5 Ft 8 In Valak Animatronic","masterSKU":"01999999","license":null,
    "pricing":[{"original":"299.99","sale":"299.99"}],
    "inventory":[{"variantSKU":"1","onlineInventory":true}]}};
</script></body></html>
"""

VALAK = MatchRule(name_all=["animatronic"], name_any=["valak", "the nun"], license_any=["the nun"])


def test_redirect_flag_detected():
    assert is_product_redirect("https://www.spirithalloween.com/product/x/1.uts?utm_search_redirect=true")
    assert is_product_redirect("https://www.spirithalloween.com/product/x/1.uts")
    assert not is_product_redirect("https://www.spirithalloween.com/catalog/search.scmd?query=z")


def test_parse_pdp_builds_product():
    prod = parse_pdp(PDP_HTML, "https://www.spirithalloween.com/product/valak/276445.uts?utm_search_redirect=true")
    assert prod is not None
    assert prod["name"] == "5 Ft 8 In Valak Animatronic"
    assert prod["sku"] == "01999999"
    assert prod["final_price"] == "299.99"
    assert prod["online_stock_quantity"] == 1      # onlineInventory true
    assert prod["_source"] == "pdp"


def test_parse_pdp_product_matches_target():
    prod = parse_pdp(PDP_HTML, "https://www.spirithalloween.com/product/valak/276445.uts?utm_search_redirect=true")
    assert is_target(prod, VALAK)


def test_parse_pdp_returns_none_for_search_page():
    # A normal search page (no redirect flag, no product pageType) isn't a PDP.
    assert parse_pdp("<html><body>results</body></html>", SEARCH_URL := "https://x/search.scmd?query=q") is None


def test_redirect_with_unparseable_datastore_still_hits():
    # URL says it's a product redirect, but dataStore is missing — we must still
    # return a product (name from <title>) rather than miss the listing.
    html = "<html><head><title>6 Ft Pennywise Animatronic - It - Spirithalloween.com</title></head><body></body></html>"
    prod = parse_pdp(html, "https://www.spirithalloween.com/product/pennywise/9.uts?utm_search_redirect=true")
    assert prod is not None
    assert prod["name"] == "6 Ft Pennywise Animatronic - It"
    assert prod["_stock_known"] is False
    assert is_target(prod, PENNYWISE)    # name carries both "pennywise" and "animatronic"


# --- Stock-state dedup (OOS -> in-stock re-alerts) --------------------------

def _prod(sku, qty):
    return {"sku": sku, "name": "6 Ft Pennywise Animatronic", "online_stock_quantity": qty}


def test_stock_state_values():
    assert stock_state(_prod("s1", 0)) == "oos"
    assert stock_state(_prod("s1", 5)) == "in"
    assert stock_state({"_source": "pdp", "_stock_known": False, "sku": "s1"}) == "unknown"


def test_state_key_changes_on_stock_transition():
    # Same SKU, different stock -> different dedup key, so the in-stock ping fires
    # even after the coming-soon ping marked the OOS state seen.
    oos = state_key(_prod("SKU123", 0))
    instock = state_key(_prod("SKU123", 7))
    assert oos != instock
    seen = [oos]                       # coming-soon already alerted
    assert instock not in seen         # -> in-stock still fires


def test_state_key_stable_when_stock_unchanged():
    seen = [state_key(_prod("SKU123", 0))]
    assert state_key(_prod("SKU123", 0)) in seen   # no duplicate coming-soon ping


# --- Direct product-URL fetch path ------------------------------------------

def test_parse_pdp_direct_url_no_redirect_flag():
    # A direct GET of a /product/ URL (no utm_search_redirect) is still a PDP.
    prod = parse_pdp(PDP_HTML, "https://www.spirithalloween.com/product/valak/276445.uts")
    assert prod is not None
    assert prod["sku"] == "01999999"
