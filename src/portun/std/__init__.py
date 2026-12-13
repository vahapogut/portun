"""Python modules behind the starter definitions in ``defs/`` (SPEC §8.4).

They are ordinary extern modules: Portun imports them normally and calls them outside the
pure-call window, after the checker and the runtime have checked every argument (§6.5). The
security of a call comes from its declaration (``@sink``, ``dest[...]``, ``trusted[...]``),
not from these modules; they only refuse what no declaration could make safe.
"""
