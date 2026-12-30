"""Check the configured language provider without printing request or response text."""
from procureai.llm.factory import get_provider
from procureai.llm.provider import ProviderUnavailable


def main() -> int:
    try:
        provider = get_provider()
        provider.generate_text("No procurement policy evidence supplied.")
    except ProviderUnavailable:
        print("Configured language provider unavailable.")
        return 1
    print("Configured language provider responded (" + provider.name + ").")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
