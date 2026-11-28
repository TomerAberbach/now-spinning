"""The dispatcher a process hands its events to, built from its config: the
sinks whose sections are on, and the enricher over the fact finder and the
suggester the config asks for. A disabled feature is absent rather than
present and silent, so nothing downstream holds an ``if disabled`` branch."""

from __future__ import annotations

from typing import TYPE_CHECKING

from ..collection.collection import Collection
from ..collection.geocode import NominatimGeocoder
from ..collection.places import (
    Place,
    PlaceCache,
    PlaceLocator,
    Places,
    place_cache_path,
)
from ..collection.source import ContactSource
from ..config import Config
from ..history import HistoryReader
from ..live_state import LiveObserver
from .endings import EndingEnricher
from .fact_finder import CollectionFactFinder, FactFinder
from .history import HistorySink
from .live import LiveSink
from .sinks import EventDispatcher, EventSink
from .suggester import HistorySuggester, Suggester
from .webhook import WebhookSink

if TYPE_CHECKING:
    from .eink import EinkSink
    from .eink.idle import IdleScreens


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
    live_observer: LiveObserver,
    *,
    eink_sink: EinkSink | None = None,
) -> EventDispatcher:
    """``eink_sink`` joins the sinks the config turns on. ``live_observer`` is
    told of every event, whatever the config."""
    return EventDispatcher(
        [LiveSink(live_observer), *_sinks(config, eink_sink)],
        enricher=_enricher(config, collection, locator),
    )


def _sinks(config: Config, eink_sink: EinkSink | None) -> list[EventSink]:
    sinks: list[EventSink] = []
    if config.webhook.enabled:
        sinks.append(WebhookSink(config.webhook))
    if config.history.enabled:
        sinks.append(HistorySink(config.history))
    if eink_sink is not None:
        sinks.append(eink_sink)
    return sinks


def build_eink_sink(
    config: Config,
    collection: Collection,
    locator: PlaceLocator | None,
    live_observer: LiveObserver,
) -> EinkSink | None:
    """The e-ink panel's sink, where ``[eink]`` is on."""
    if not config.eink.enabled:
        return None
    from .eink import EinkSink

    return EinkSink(
        config.eink,
        idle_screens=build_idle_screens(
            config, collection, locator, build_history_reader(config)
        ),
        show_status=live_observer.show_panel,
    )


def build_history_reader(config: Config) -> HistoryReader | None:
    return HistoryReader(config.history.dir) if config.history.enabled else None


def build_idle_screens(
    config: Config,
    collection: Collection,
    places: Places | None,
    history_reader: HistoryReader | None,
) -> IdleScreens:
    from .eink.idle import IdleScreens

    return IdleScreens(
        history_reader=history_reader,
        collection=collection,
        places=places,
        home=_home(config),
        units=config.units,
        journal_dir=(
            config.journal.dir
            if config.journal.enabled and config.journal.levels
            else None
        ),
    )


def _enricher(
    config: Config, collection: Collection, locator: PlaceLocator | None
) -> EndingEnricher | None:
    # Config refuses facts or suggestions without the history, which both rank on.
    if not (config.facts.enabled or config.suggest.enabled):
        return None
    return EndingEnricher(
        HistoryReader(config.history.dir),
        fact_finder=_fact_finder(config, collection, locator),
        suggester=_suggester(config, collection),
    )


def _fact_finder(
    config: Config, collection: Collection, locator: PlaceLocator | None
) -> FactFinder | None:
    if not config.facts.enabled:
        return None
    return CollectionFactFinder(
        collection, locator=locator, home=_home(config), units=config.units
    )


def _suggester(config: Config, collection: Collection) -> Suggester | None:
    if not config.suggest.enabled:
        return None
    return HistorySuggester(config.suggest, collection)


def _home(config: Config) -> Place | None:
    location = config.home.location
    return None if location is None else Place(*location)
