"""The dispatcher a process hands its events to, built from its config: the
sinks whose sections are on, and the enricher over the fact finder and the
recommender the config asks for. A disabled feature is absent rather than
present and silent, so nothing downstream holds an ``if disabled`` branch."""

from __future__ import annotations

from ..collection.collection import Collection
from ..collection.geocode import NominatimGeocoder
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
    config: Config, collection: Collection, contact_source: ContactSource
) -> EventDispatcher:
    return EventDispatcher(
        _sinks(config, collection),
        enricher=_enricher(config, collection, contact_source),
    )


def _sinks(config: Config, collection: Collection) -> list[EventSink]:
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
            collection=collection,
            home=_home(config),
        )
        sinks.append(EinkSink(config.eink, idle_screens=idle_screens))
    return sinks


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
    home = _home(config)
    locator = (
        None
        if home is None
        else PlaceLocator(
            home,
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


def _home(config: Config) -> Place | None:
    location = config.home.location
    return None if location is None else Place(*location)
