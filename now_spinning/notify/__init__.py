"""The dispatcher a process hands its events to, built from its config: the
sinks whose sections are on, and the enricher over the fact finder and the
recommender the config asks for. A disabled feature is absent rather than
present and silent, so nothing downstream holds an ``if disabled`` branch."""

from __future__ import annotations

from datetime import timedelta

from ..collection.collection import Collection
from ..collection.covers import CoverCache, Covers, cover_dir
from ..collection.geocode import NominatimGeocoder
from ..collection.musicbrainz import MusicBrainzCovers
from ..collection.pacing import Pacer
from ..collection.places import Place, PlaceCache, place_cache_path
from ..collection.source import ContactSource
from ..config import Config
from ..history import HistoryReader
from .endings import EndingEnricher
from .fact_finder import CollectionFactFinder, FactFinder, PlaceLocator
from .history import HistorySink
from .recommender import HistoryRecommender, Recommender
from .sinks import EventDispatcher, EventSink
from .webhook import WebhookSink


def build_dispatcher(
    config: Config,
    collection: Collection,
    contact_source: ContactSource,
    *,
    musicbrainz_pacer: Pacer,
) -> EventDispatcher:
    return EventDispatcher(
        _sinks(config, collection, musicbrainz_pacer),
        enricher=_enricher(config, collection, contact_source),
    )


def _sinks(
    config: Config, collection: Collection, musicbrainz_pacer: Pacer
) -> list[EventSink]:
    sinks: list[EventSink] = []
    if config.webhook.enabled:
        sinks.append(WebhookSink(config.webhook))
    if config.history.enabled:
        sinks.append(HistorySink(config.history))
    if config.eink.enabled:
        from .eink import EinkSink
        from .eink.idle import IdleScreens

        idle_screens = IdleScreens(
            history_reader=(
                HistoryReader(config.history.dir) if config.history.enabled else None
            ),
            covers=_covers(config, collection, musicbrainz_pacer),
        )
        sinks.append(EinkSink(config.eink, idle_screens=idle_screens))
    return sinks


def _covers(
    config: Config, collection: Collection, musicbrainz_pacer: Pacer
) -> Covers | None:
    """The covers are the suggested records', looked up on MusicBrainz, so
    they need both."""
    if not (config.recommend.enabled and config.musicbrainz.enabled):
        return None
    return CoverCache(
        cover_dir(config.cache_dir),
        collection,
        MusicBrainzCovers(config.musicbrainz, pacer=musicbrainz_pacer),
        ttl=timedelta(days=config.musicbrainz.cache_ttl_days),
    )


def _enricher(
    config: Config, collection: Collection, contact_source: ContactSource
) -> EndingEnricher | None:
    # Config refuses facts or recommend without the history, which both rank on.
    if not (config.facts.enabled or config.recommend.enabled):
        return None
    return EndingEnricher(
        HistoryReader(config.history.dir),
        fact_finder=_fact_finder(config, collection, contact_source),
        recommender=_recommender(config, collection),
    )


def _fact_finder(
    config: Config, collection: Collection, contact_source: ContactSource
) -> FactFinder | None:
    if not config.facts.enabled:
        return None
    location = config.facts.location
    locator = (
        None
        if location is None
        else PlaceLocator(
            Place(*location),
            PlaceCache(place_cache_path(config.cache_dir)),
            contact_source=contact_source,
            geocoder=NominatimGeocoder(),
        )
    )
    return CollectionFactFinder(collection, locator=locator)


def _recommender(config: Config, collection: Collection) -> Recommender | None:
    if not config.recommend.enabled:
        return None
    return HistoryRecommender(config.recommend, collection)
