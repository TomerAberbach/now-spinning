"""The records on the shelf: what they are, where they come from, and how a
session asks about them.

``release.py`` is what a collection holds and both shapes a release takes on
disk. ``collection.py`` is the interface every caller depends on, with
``matching.py`` the fuzzy match behind it and ``titles.py`` what a title is
once matching has read it. ``source.py`` is where releases come from and
``discogs/`` the one source. ``cache.py`` is where a fetch is kept between
processes. ``live.py`` composes those into the collection a running session
reads, with ``durations.py`` laying the durations sessions have measured over
the tracklists. ``places.py`` is where the companies a release names are.
"""
