"""InvestmentTracker public entry point."""


def main() -> None:
    from investment_tracker.cli import main as run

    run()
