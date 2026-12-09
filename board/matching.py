import re
from datetime import date
from heapq import nlargest
from operator import itemgetter

from .models import Listing

MATCH_WINDOW_DAYS = 7
MATCH_LIMIT = 3
WORD_PATTERN = re.compile(r"[^\W_]{3,}")
STOP_WORDS = {"без", "была", "были", "было", "возле", "для", "есть", "который", "могла", "могли", "после", "рядом", "уже", "это"}


def words(text):
    return set(WORD_PATTERN.findall(text.casefold().replace("ё", "е"))) - STOP_WORDS


def find_matches(listing, candidates):
    if listing.status != Listing.Status.PUBLISHED:
        return []

    event_day = listing.event_date.toordinal()
    earliest = date.fromordinal(max(date.min.toordinal(), event_day - MATCH_WINDOW_DAYS))
    latest = date.fromordinal(min(date.max.toordinal(), event_day + MATCH_WINDOW_DAYS))
    opposite_kind = Listing.Kind.FOUND if listing.kind == Listing.Kind.LOST else Listing.Kind.LOST
    shortlist = candidates.filter(
        status=Listing.Status.PUBLISHED,
        kind=opposite_kind,
        category=listing.category,
        campus=listing.campus,
        event_date__range=(earliest, latest),
    ).order_by()
    title_words = words(listing.title)
    description_words = title_words | words(listing.description)

    def ranked_candidates():
        for candidate in shortlist.iterator():
            candidate_title = words(candidate.title)
            candidate_description = candidate_title | words(candidate.description)
            shared_words = 2 * len(title_words & candidate_title) + len(description_words & candidate_description)
            if shared_words:
                days_apart = abs((candidate.event_date - listing.event_date).days)
                yield (shared_words, -days_apart, candidate.created_at, candidate.pk), candidate

    top_matches = nlargest(MATCH_LIMIT, ranked_candidates(), key=itemgetter(0))
    return [candidate for _, candidate in top_matches]
