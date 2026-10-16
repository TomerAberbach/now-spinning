"""The dispatcher a process hands its events to, built from its config: the
sinks whose sections are on, and the enricher over the fact finder and the
recommender the config asks for. A disabled feature is absent rather than
present and silent, so nothing downstream holds an ``if disabled`` branch."""

from __future__ import annotations

from typing import TYPE_CHECKING

from ..collection.collection import Collection
from ..collection.geocode import NominatimGeocoder
from ..collection.places import Place, PlaceCache, PlaceLocator, place_cache_path
from ..collection.source import ContactSource
from ..config import Config
from ..history import HistoryReader
from .endings import EndingEnricher
from .fact_finder import CollectionFactFinder, FactFinder
from .history import HistorySink
from .recommender import HistoryRecommender, Recommender
from .sinks import EventDispatcher, EventSink
from .webhook import WebhookSink

if TYPE_CHECKING:
    from .eink import EinkSink


def build_locator(config: Config, contact_source: ContactSource) -> PlaceLocator | None:
    """One for the process, because each keeps the place cache whole in memory
    and writes it whole. None where neither facts nor the panel are on."""
    if not (config.eink.enabled or config.facts.enabled):
        return None
    return PlaceLocator(
        PlaceCache(place_cache_path(config.cache_dir)),
        contact_source=contact_source,
        geocoder=NominatimGeocoder(),
    )


def build_dispatcher(
    config: Config,
    collection: Collection,
    locator: PlaceLocator | None,
    *,
    panel: EinkSink | None = None,
) -> EventDispatcher:
    """``panel`` joins the sinks the config turns on."""
    return EventDispatcher(
        _sinks(config, panel),
        enricher=_enricher(config, collection, locator),
    )


def _sinks(config: Config, panel: EinkSink | None) -> list[EventSink]:
    sinks: list[EventSink] = []
    if config.webhook.enabled:
        sinks.append(WebhookSink(config.webhook))
    if config.history.enabled:
        sinks.append(HistorySink(config.history))
    if panel is not None:
        sinks.append(panel)
    return sinks


def build_panel(
    config: Config, collection: Collection, locator: PlaceLocator | None
) -> EinkSink | None:
    """The e-ink panel's sink, where ``[eink]`` is on."""
    if not config.eink.enabled:
        return None
    from .eink import EinkSink
    from .eink.idle import IdleScreens

    idle_screens = IdleScreens(
        history_reader=(
            HistoryReader(config.history.dir) if config.history.enabled else None
        ),
        collection=collection,
        locator=locator,
        home=_home(config),
        units=config.units,
        journal_dir=(
            config.journal.dir
            if config.journal.enabled and config.journal.levels
            else None
        ),
    )
    return EinkSink(config.eink, idle_screens=idle_screens)


def _enricher(
    config: Config, collection: Collection, locator: PlaceLocator | None
) -> EndingEnricher | None:
    # Config refuses facts or recommend without the history, which both rank on.
    if not (config.facts.enabled or config.recommend.enabled):
        return None
    return EndingEnricher(
        HistoryReader(config.history.dir),
        fact_finder=_fact_finder(config, collection, locator),
        recommender=_recommender(config, collection),
    )


def _fact_finder(
    config: Config, collection: Collection, locator: PlaceLocator | None
) -> FactFinder | None:
    if not config.facts.enabled:
        return None
    return CollectionFactFinder(
        collection, locator=locator, home=_home(config), units=config.units
    )


def _recommender(config: Config, collection: Collection) -> Recommender | None:
    if not config.recommend.enabled:
        return None
    return HistoryRecommender(config.recommend, collection)


def _home(config: Config) -> Place | None:
    location = config.home.location
    return None if location is None else Place(*location)
