def describe_error(error: Exception) -> str:
    """Describe a failure using only its class and numeric HTTP status."""
    name = type(error).__name__
    status = getattr(getattr(error, "response", None), "status_code", None)
    if type(status) is int and 100 <= status <= 599:
        return f"{name} (HTTP {status})"
    return name
