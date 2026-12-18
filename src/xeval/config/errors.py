"""Local configuration failure contracts shared by independent loaders."""


class ConfigurationError(ValueError):
    """Local configuration is missing, invalid, or internally inconsistent."""
