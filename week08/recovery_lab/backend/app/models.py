"""원장 키와 계좌 범위에 관한 순수 함수. 실제 종목 사실을 보충하지 않는다."""


def instrument_key(account_id: str, symbol: str) -> str:
    """기존 단일 계좌 입력의 키는 유지하고 새 계좌는 명시적으로 이름공간을 둔다.

    default는 실제 계좌번호가 아니라 이전 버전 입력을 위한 로컬 시험 식별자다.
    계좌 식별자에는 ::를 허용하지 않아 서로 다른 쌍이 같은 키가 되지 않게 한다.
    """
    return symbol if account_id == "default" else f"{account_id}::{symbol}"


def item_key(item: dict) -> str:
    return item.get("key", item.get("instrument_key", instrument_key(item.get("account_id", "default"), item["symbol"])))
