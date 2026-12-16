import random

from app.core.offer_resolution import Assignment, assign, components

FIRST = "FENG.01.01-IP.01-001/26"
SECOND = "FENG.01.01-IP.01-002/26"


def test_listings_joined_through_a_third_are_one_group() -> None:
    groups = components({"a": None, "b": None, "c": None, "d": None}, [(2, "a", "b"), (3, "b", "c")])
    assert groups == [["a", "b", "c"], ["d"]]


def test_two_call_numbers_never_share_a_group() -> None:
    assert components({"a": FIRST, "b": None, "c": SECOND}, [(2, "a", "b"), (3, "b", "c")]) == [["a", "b"], ["c"]]


def test_the_stronger_edge_decides_which_side_a_listing_joins() -> None:
    assert components({"a": FIRST, "b": None, "c": SECOND}, [(3, "a", "b"), (2, "b", "c")]) == [["a"], ["b", "c"]]


def test_a_group_keeps_its_number_once_joined() -> None:
    # c reaches a's number only through b; d brings another number and stays out
    codes = {"a": FIRST, "b": None, "c": None, "d": SECOND}
    assert components(codes, [(1, "a", "b"), (2, "b", "c"), (3, "c", "d")]) == [["a", "b", "c"], ["d"]]


def test_the_groups_do_not_depend_on_the_order_of_the_edges() -> None:
    codes = dict.fromkeys("abcdefgh") | {"c": FIRST, "f": SECOND}
    edges = [(1, "a", "b"), (2, "b", "c"), (3, "c", "d"), (3, "d", "f"), (2, "f", "g"), (3, "e", "h")]
    expected = components(codes, edges)
    assert expected == [["a", "b", "c", "d"], ["e", "h"], ["f", "g"]]
    for seed in range(20):
        shuffled = edges[:]
        random.Random(seed).shuffle(shuffled)
        assert components(codes, shuffled) == expected


def test_offers_that_did_not_change_keep_their_ids() -> None:
    assert assign([["a", "b"], ["c"]], {"a": 1, "b": 1, "c": 2}) == Assignment([1, 2], {})


def test_a_merged_group_keeps_the_oldest_id_and_the_other_becomes_its_alias() -> None:
    assert assign([["a", "b"]], {"a": 7, "b": 3}) == Assignment([3], {7: 3})


def test_a_split_leaves_the_id_with_the_larger_part() -> None:
    assert assign([["a"], ["b", "c"]], {"a": 5, "b": 5, "c": 5}) == Assignment([None, 5], {})


def test_an_even_split_leaves_the_id_with_the_first_group() -> None:
    assert assign([["a"], ["b"]], {"a": 5, "b": 5}) == Assignment([5, None], {})


def test_an_offer_follows_most_of_its_listings_even_into_a_merge() -> None:
    # Offer 5 lost a to the group of offer 9; most of it went on with c and d
    assert assign([["a", "b"], ["c", "d"]], {"a": 5, "b": 9, "c": 5, "d": 5}) == Assignment([9, 5], {})


def test_a_listing_without_an_offer_joins_its_group_or_gets_a_new_one() -> None:
    assert assign([["a"], ["b", "c"]], {"a": None, "b": None, "c": 4}) == Assignment([None, 4], {})
