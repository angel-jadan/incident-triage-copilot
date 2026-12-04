def plural(n: int, word: str) -> str:
    """'1 alert', '2 alerts', '0 alerts'."""
    return f"{n} {word}" + ("" if n == 1 else "s")
