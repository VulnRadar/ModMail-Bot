class Cache:
    """
    The bot's shared internal cache.

    These attributes can be accessed globally but should be used sparingly,
    as there is no explicit way to track their usage across the codebase.
    Use this cache only when it is not feasible to pass data locally.

    Attributes
    ----------
    help_sync : bool
        Flag indicating if help sync is enabled. Default is False.
    total_users : int
        Total number of users. Default is 0.
    total_premium : int
        Total number of premium users. Default is 0.
    """

    help_sync: bool = False
