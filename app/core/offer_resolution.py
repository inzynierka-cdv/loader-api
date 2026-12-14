"""One offer per call, whichever sources list it (entity resolution).

Listings (silver.call rows) are the nodes of a graph and silver.v_offer_edge gives its edges: the same call number, the
same link, a match of attributes (migration 017). An offer is a connected component, found with union-find (disjoint
sets). Two listings with different call numbers never end up in one component (a cannot-link constraint), so a shared
link or a loose match cannot merge calls that say they are different.

Offer ids are what users save, so they move as little as possible: an existing offer stays with the component holding
most of its listings, a component keeps the oldest id that stays with it, and the other ids that stay with it become
aliases of that one (silver.offer_alias). Only a component left without an id gets a new offer.
"""

import logging
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from sqlalchemy import Connection, text

logger = logging.getLogger(__name__)


def components(codes: Mapping[str, str | None], edges: Iterable[tuple[int, str, str]]) -> list[list[str]]:
    """Listings grouped by the edges between them; each group and the list of groups are sorted.

    `codes` gives every listing its call number (None when it has none); an edge is (strength, a, b). Edges are taken
    strongest first and then by listing, so the result does not depend on the order the database returns them in.
    A union that would put two call numbers in one group is refused.
    """
    parent = {listing: listing for listing in codes}
    # A group's call number, kept on its root
    code = dict(codes)

    def find(listing: str) -> str:
        while parent[listing] != listing:
            # Path halving: each visited node skips to its grandparent, so later finds are short
            parent[listing] = parent[parent[listing]]
            listing = parent[listing]
        return listing

    for _, a, b in sorted(edges):
        root_a, root_b = find(a), find(b)
        if root_a == root_b:
            continue
        if code[root_a] and code[root_b] and code[root_a] != code[root_b]:
            continue
        root, child = sorted((root_a, root_b))
        parent[child] = root
        code[root] = code[root_a] or code[root_b]

    groups: dict[str, list[str]] = defaultdict(list)
    for listing in sorted(codes):
        groups[find(listing)].append(listing)
    return sorted(groups.values())


@dataclass(frozen=True)
class Assignment:
    """The offer id each group keeps (None: it needs a new offer) and the ids merged into another one."""

    offers: list[int | None]
    aliases: dict[int, int]


def assign(groups: list[list[str]], current: Mapping[str, int | None]) -> Assignment:
    """Offer ids for the groups, changing as few as possible.

    An existing offer stays with the group holding most of its listings; a tie goes to the group listed first. A group
    keeps the smallest, so oldest, id that stays with it; the others that stay with it were merged into it.
    """
    tally: dict[int, Counter[int]] = defaultdict(Counter)
    for index, group in enumerate(groups):
        for listing in group:
            offer = current.get(listing)
            if offer is not None:
                tally[offer][index] += 1

    staying: dict[int, list[int]] = defaultdict(list)
    for offer, counts in tally.items():
        home = min(counts, key=lambda index: (-counts[index], index))
        staying[home].append(offer)

    offers: list[int | None] = []
    aliases: dict[int, int] = {}
    for index in range(len(groups)):
        ids = sorted(staying[index])
        offers.append(ids[0] if ids else None)
        aliases.update({merged: ids[0] for merged in ids[1:]})
    return Assignment(offers, aliases)


_LISTINGS = text("SELECT call_number, call_code, offer_id FROM silver.call")
_EDGES = text("SELECT strength, a, b FROM silver.v_offer_edge")
_NEW_OFFER = text(
    "INSERT INTO silver.offer (title, url, first_seen_at, last_seen_at) "
    "SELECT title, url, last_seen_at, last_seen_at FROM silver.call WHERE call_number = :listing "
    "RETURNING offer_id"
)
_MOVE = text(
    """
    UPDATE silver.call c
    SET offer_id = m.offer_id
    FROM unnest(CAST(:listings AS text[]), CAST(:offers AS bigint[])) AS m(call_number, offer_id)
    WHERE c.call_number = m.call_number
    """
)
_ALIAS = text(
    """
    INSERT INTO silver.offer_alias (alias_id, offer_id)
    SELECT * FROM unnest(CAST(:merged AS bigint[]), CAST(:kept AS bigint[]))
    ON CONFLICT (alias_id) DO UPDATE SET offer_id = EXCLUDED.offer_id, merged_at = now()
    """
)
# Aliases of an offer merged now follow it, or deleting that offer would take them along (ON DELETE CASCADE)
_FLATTEN = text(
    """
    UPDATE silver.offer_alias a
    SET offer_id = m.kept
    FROM unnest(CAST(:merged AS bigint[]), CAST(:kept AS bigint[])) AS m(merged, kept)
    WHERE a.offer_id = m.merged
    """
)
_DROP_EMPTY = text(
    "DELETE FROM silver.offer o WHERE NOT EXISTS (SELECT 1 FROM silver.call c WHERE c.offer_id = o.offer_id)"
)
# The offer is named by its best listing, in the order the marts use; first_seen_at only ever moves back
_META = text(
    """
    UPDATE silver.offer o
    SET title = w.title,
        url = w.url,
        first_seen_at = LEAST(o.first_seen_at, w.first_seen_at),
        last_seen_at = w.last_seen_at
    FROM (
        SELECT DISTINCT ON (offer_id) offer_id, title, url,
               min(last_seen_at) OVER (PARTITION BY offer_id) AS first_seen_at,
               max(last_seen_at) OVER (PARTITION BY offer_id) AS last_seen_at
        FROM silver.call
        WHERE offer_id IS NOT NULL
        ORDER BY offer_id, silver.source_priority(source), last_seen_at DESC, call_number
    ) w
    WHERE o.offer_id = w.offer_id
      AND (o.title, o.url, o.first_seen_at, o.last_seen_at)
          IS DISTINCT FROM (w.title, w.url, LEAST(o.first_seen_at, w.first_seen_at), w.last_seen_at)
    """
)


def resolve_offers(conn: Connection) -> dict[str, int]:
    """Recompute the offers from the listings and store them, in the caller's transaction."""
    # Loads wait until the offers are stored: a listing added halfway would miss its edges
    conn.execute(text("LOCK TABLE silver.call IN SHARE ROW EXCLUSIVE MODE"))
    listings = conn.execute(_LISTINGS).all()
    current = {row.call_number: row.offer_id for row in listings}
    edges = [(row.strength, row.a, row.b) for row in conn.execute(_EDGES)]
    groups = components({row.call_number: row.call_code for row in listings}, edges)
    plan = assign(groups, current)

    target: dict[str, int] = {}
    created = 0
    for group, offer in zip(groups, plan.offers, strict=True):
        if offer is None:
            offer = conn.execute(_NEW_OFFER, {"listing": group[0]}).scalar_one()
            created += 1
        target.update(dict.fromkeys(group, offer))

    moved = {listing: offer for listing, offer in target.items() if current[listing] != offer}
    if moved:
        conn.execute(_MOVE, {"listings": list(moved), "offers": list(moved.values())})
    if plan.aliases:
        pairs = {"merged": list(plan.aliases), "kept": list(plan.aliases.values())}
        conn.execute(_ALIAS, pairs)
        conn.execute(_FLATTEN, pairs)
    removed = conn.execute(_DROP_EMPTY).rowcount
    conn.execute(_META)

    result = {
        "offers": len(groups),
        "listings_moved": len(moved),
        "offers_created": created,
        "offers_merged": len(plan.aliases),
        "offers_removed": removed,
    }
    logger.info("Resolved offers: %s", result)
    return result
