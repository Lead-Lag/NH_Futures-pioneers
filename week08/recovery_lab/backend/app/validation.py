"""화면에서 받은 실행 선언을 검증하고 JSON으로 저장할 수 있게 정규화한다."""

from datetime import date, datetime
from decimal import Decimal, InvalidOperation

from .case_catalog import load_case


def decimal_string(value: Decimal) -> str:
    """지수 표기와 부동소수점 오차를 원장/API 경계 밖으로 내보내지 않는다."""
    text = format(value, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text if text not in ("-0", "") else "0"


def tick_aligned(value: Decimal, tick: Decimal) -> bool:
    """Decimal의 기본 정밀도보다 긴 입력도 반올림 없이 틱 정렬을 확인한다."""
    value_numerator, value_denominator = value.as_integer_ratio()
    tick_numerator, tick_denominator = tick.as_integer_ratio()
    return (value_numerator * tick_denominator) % (value_denominator * tick_numerator) == 0


def validate_input(raw: object) -> dict:
    errors: list[dict] = []

    def error(field: str, message: str) -> None:
        errors.append({"field": field, "message": message})

    def number(value: object, field: str, *, positive: bool = True) -> Decimal | None:
        try:
            if isinstance(value, bool) or value is None or isinstance(value, (dict, list)):
                raise InvalidOperation
            result = Decimal(str(value))
            if not result.is_finite() or (result <= 0 if positive else result < 0):
                raise InvalidOperation
            return result
        except (InvalidOperation, ValueError, TypeError):
            error(field, "유한한 양수를 입력하세요." if positive else "0 이상의 유한한 수를 입력하세요.")
            return None

    def integer(value: object, field: str, *, positive: bool = True) -> int | None:
        # bool은 int의 하위형이므로 반드시 먼저 배제한다. 수량의 1.0도 허용하지 않는다.
        if not isinstance(value, int) or isinstance(value, bool) or (value <= 0 if positive else value < 0):
            error(field, "양의 정수를 입력하세요." if positive else "0 이상의 정수를 입력하세요.")
            return None
        return value

    if not isinstance(raw, dict):
        return {"valid": False, "errors": [{"field": "$", "message": "실행 입력은 객체여야 합니다."}]}

    case_id = raw.get("case_id")
    case = None
    try:
        case = load_case(case_id)
    except (ValueError, TypeError):
        error("case_id", "지원하지 않는 케이스입니다.")

    title = raw.get("title")
    if not isinstance(title, str) or not title.strip():
        error("title", "실행 제목을 입력하세요.")
    elif len(title.strip()) > 200:
        error("title", "실행 제목은 200자 이하여야 합니다.")

    durations: dict[str, float] = {}
    for field in ("observation_seconds", "activation_timeout_seconds", "client_timeout_seconds", "response_delay_seconds"):
        value = number(raw.get(field), field, positive=field != "response_delay_seconds")
        if value is not None:
            try:
                normalized = float(value)
            except (OverflowError, ValueError):
                normalized = float("inf")
            if normalized == float("inf") or (normalized == 0 and field != "response_delay_seconds") or (field == "observation_seconds" and not Decimal(1) <= value <= Decimal(300)):
                error(field, "관찰 시간은 1~300초여야 합니다." if field == "observation_seconds" else "시간이 너무 큽니다.")
            else:
                durations[field] = normalized
    if case_id == "accepted_response_lost" and durations.get("response_delay_seconds", 0) <= durations.get("client_timeout_seconds", float("inf")):
        error("response_delay_seconds", "응답 지연 시간은 클라이언트 제한 시간보다 길어야 합니다.")

    goal = raw.get("goal")
    if goal not in ("restore_initial", "hold_declared"):
        error("goal", "restore_initial 또는 hold_declared를 선택하세요.")
    elif case is not None and goal not in case["allowed_goals"]:
        error("goal", "이 케이스에서 허용하지 않는 목표입니다.")

    instruments_raw = raw.get("instruments")
    instruments: list[dict] = []
    instruments_by_symbol: dict[str, dict] = {}
    if not isinstance(instruments_raw, list) or not 1 <= len(instruments_raw) <= 2:
        error("instruments", "종목을 1~2개 입력하세요.")
        instruments_raw = []
    for index, item in enumerate(instruments_raw):
        prefix = f"instruments[{index}]"
        if not isinstance(item, dict):
            error(prefix, "종목 정보는 객체여야 합니다.")
            continue
        symbol, name = item.get("symbol"), item.get("name")
        valid_symbol = isinstance(symbol, str) and bool(symbol.strip())
        if not valid_symbol:
            error(f"{prefix}.symbol", "종목 코드를 입력하세요.")
        elif symbol.strip() in instruments_by_symbol:
            error(f"{prefix}.symbol", "종목 코드는 서로 달라야 합니다.")
        if not isinstance(name, str) or not name.strip():
            error(f"{prefix}.name", "종목명을 입력하세요.")
        values = {field: number(item.get(field), f"{prefix}.{field}") for field in ("tick_size", "multiplier", "last", "bid", "ask")}
        tick = values["tick_size"]
        for field in ("last", "bid", "ask"):
            value = values[field]
            if tick is not None and value is not None and not tick_aligned(value, tick):
                error(f"{prefix}.{field}", "가격은 틱 크기의 정수배여야 합니다.")
        if all(values[field] is not None for field in ("bid", "last", "ask")) and not values["bid"] <= values["last"] <= values["ask"]:
            error(prefix, "매수호가 ≤ 현재가 ≤ 매도호가 순서여야 합니다.")
        orderable = integer(item.get("orderable_quantity"), f"{prefix}.orderable_quantity", positive=False)
        initial = item.get("initial_position")
        if not isinstance(initial, int) or isinstance(initial, bool):
            error(f"{prefix}.initial_position", "초기 포지션을 정수로 명시하세요.")
        elif initial != 0:
            error(f"{prefix}.initial_position", "이번 주차의 모든 케이스는 초기 포지션 0을 요구합니다.")
        expiry = item.get("last_trade_date")
        try:
            if not isinstance(expiry, str) or date.fromisoformat(expiry).isoformat() != expiry:
                raise ValueError
        except ValueError:
            error(f"{prefix}.last_trade_date", "최종 거래일을 YYYY-MM-DD 형식의 실제 날짜로 입력하세요.")

        bars: list[dict] = []
        bars_raw = item.get("bars", [])
        if not isinstance(bars_raw, list):
            error(f"{prefix}.bars", "차트 데이터는 배열이어야 합니다.")
            bars_raw = []
        for bar_index, bar in enumerate(bars_raw):
            bp = f"{prefix}.bars[{bar_index}]"
            if not isinstance(bar, dict):
                error(bp, "봉 데이터는 객체여야 합니다.")
                continue
            start = bar.get("start")
            try:
                if not isinstance(start, str) or "T" not in start:
                    raise ValueError
                datetime.fromisoformat(start.replace("Z", "+00:00"))
            except ValueError:
                error(f"{bp}.start", "봉 시작 시각은 ISO 날짜/시간이어야 합니다.")
            prices = {field: number(bar.get(field), f"{bp}.{field}") for field in ("open", "high", "low", "close")}
            for field, value in prices.items():
                if tick is not None and value is not None and not tick_aligned(value, tick):
                    error(f"{bp}.{field}", "봉 가격은 틱 크기의 정수배여야 합니다.")
            if all(value is not None for value in prices.values()) and not (prices["low"] <= min(prices["open"], prices["close"]) <= max(prices["open"], prices["close"]) <= prices["high"]):
                error(bp, "저가·고가가 시가와 종가를 포함해야 합니다.")
            volume = integer(bar.get("volume"), f"{bp}.volume", positive=False)
            bars.append({"start": start, **{field: decimal_string(value) if value is not None else None for field, value in prices.items()}, "volume": volume})
        normalized = {
            "symbol": symbol.strip() if valid_symbol else symbol,
            "name": name.strip() if isinstance(name, str) else name,
            **{field: decimal_string(value) if value is not None else None for field, value in values.items()},
            "orderable_quantity": orderable,
            "last_trade_date": expiry,
            "initial_position": initial,
            "bars": bars,
        }
        instruments.append(normalized)
        if valid_symbol:
            instruments_by_symbol[symbol.strip()] = normalized

    intents_raw = raw.get("intents")
    intents: list[dict] = []
    if not isinstance(intents_raw, list) or not 1 <= len(intents_raw) <= 2:
        error("intents", "진입 선언을 1~2개 입력하세요.")
        intents_raw = []
    if case is not None and not case["min_intents"] <= len(intents_raw) <= case["max_intents"]:
        error("intents", f"이 케이스는 진입 선언 {case['min_intents']}~{case['max_intents']}개가 필요합니다.")
    intent_symbols: set[str] = set()
    for index, intent in enumerate(intents_raw):
        prefix = f"intents[{index}]"
        if not isinstance(intent, dict):
            error(prefix, "진입 선언은 객체여야 합니다.")
            continue
        symbol, side = intent.get("symbol"), intent.get("side")
        if not isinstance(symbol, str) or symbol not in instruments_by_symbol:
            error(f"{prefix}.symbol", "입력한 종목의 코드를 선택하세요.")
        elif symbol in intent_symbols:
            error(f"{prefix}.symbol", "진입 선언은 서로 다른 종목이어야 합니다.")
        else:
            intent_symbols.add(symbol)
        if side not in ("BUY", "SELL"):
            error(f"{prefix}.side", "BUY 또는 SELL을 입력하세요.")
        quantity = integer(intent.get("quantity"), f"{prefix}.quantity")
        instrument = instruments_by_symbol.get(symbol) if isinstance(symbol, str) else None
        if instrument is not None and quantity is not None and instrument["orderable_quantity"] is not None and quantity > instrument["orderable_quantity"]:
            error(f"{prefix}.quantity", "선언 수량이 입력한 주문 가능 수량을 초과합니다.")
        intents.append({"symbol": symbol, "side": side, "quantity": quantity})
    if instruments_by_symbol and intent_symbols != set(instruments_by_symbol):
        error("intents", "각 입력 종목에 대해 진입을 하나씩 선언하세요.")

    target = integer(raw.get("target_intent_index"), "target_intent_index", positive=False)
    if target is not None and target >= len(intents_raw):
        error("target_intent_index", "선언한 진입 중 장애 대상을 선택하세요.")
    if errors:
        return {"valid": False, "errors": errors}
    resolved = {"case_id": case_id, "title": title.strip(), **durations, "target_intent_index": target, "goal": goal, "instruments": instruments, "intents": intents}
    summary = {
        "case_title": case["title"], "goal": goal, "instrument_count": len(instruments),
        "declared_quantities": {item["symbol"]: item["quantity"] for item in intents},
        "initial_positions": {item["symbol"]: item["initial_position"] for item in instruments},
        "quotes_mode": "static_user_input", "real_nh_calls": False,
    }
    return {"valid": True, "errors": [], "resolved": resolved, "summary": summary}
