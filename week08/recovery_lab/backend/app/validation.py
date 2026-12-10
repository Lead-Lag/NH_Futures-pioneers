"""화면에서 받은 실행 선언을 검증하고 JSON으로 저장할 수 있게 정규화한다."""

from datetime import date, datetime
from decimal import Decimal, InvalidOperation

from .case_catalog import load_case
from .models import instrument_key, item_key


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
    if case_id in {"accepted_response_lost", "ambiguous_order_candidates", "history_visibility_delayed", "request_lost_before_acceptance", "timestamp_boundary"} and durations.get("response_delay_seconds", 0) <= durations.get("client_timeout_seconds", float("inf")):
        error("response_delay_seconds", "응답 지연 시간은 클라이언트 제한 시간보다 길어야 합니다.")

    goal = raw.get("goal")
    if goal not in ("restore_initial", "hold_declared"):
        error("goal", "restore_initial 또는 hold_declared를 선택하세요.")
    elif case is not None and goal not in case["allowed_goals"]:
        error("goal", "이 케이스에서 허용하지 않는 목표입니다.")

    instruments_raw = raw.get("instruments")
    instruments: list[dict] = []
    instruments_by_symbol: dict[str, dict] = {}
    account_markets: dict[str, str] = {}
    if not isinstance(instruments_raw, list) or not 1 <= len(instruments_raw) <= 16:
        error("instruments", "종목을 1~16개 입력하세요.")
        instruments_raw = []
    for index, item in enumerate(instruments_raw):
        prefix = f"instruments[{index}]"
        if not isinstance(item, dict):
            error(prefix, "종목 정보는 객체여야 합니다.")
            continue
        symbol, name = item.get("symbol"), item.get("name")
        # 계좌는 사용자가 정한 로컬 이름이다. 실제 계좌번호를 요구하지 않는다.
        account_id = item.get("account_id", "default")
        market = item.get("market", "domestic")
        exchange = item.get("exchange", "")
        if not isinstance(account_id, str) or not account_id.strip() or "::" in account_id or len(account_id) > 80:
            error(f"{prefix}.account_id", "계좌 식별자는 비어 있지 않은 80자 이하 문자열이며 ::를 포함할 수 없습니다.")
            account_id = "default"
        account_id = account_id.strip()
        if market not in ("domestic", "overseas"):
            error(f"{prefix}.market", "domestic 또는 overseas를 선택하세요.")
        if account_id in account_markets and account_markets[account_id] != market:
            error(f"{prefix}.market", "같은 계좌 식별자에는 하나의 시장만 사용할 수 있습니다.")
        account_markets[account_id] = market
        if not isinstance(exchange, str) or (market == "overseas" and not exchange.strip()):
            error(f"{prefix}.exchange", "해외 종목은 조회용 거래소 코드를 직접 입력하세요.")
            exchange = ""
        valid_symbol = isinstance(symbol, str) and bool(symbol.strip())
        key = instrument_key(account_id, symbol.strip()) if valid_symbol else ""
        if not valid_symbol:
            error(f"{prefix}.symbol", "종목 코드를 입력하세요.")
        elif key in instruments_by_symbol:
            error(f"{prefix}.symbol", "같은 계좌의 종목 코드는 서로 달라야 합니다.")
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
        expiry = item.get("last_trade_date")
        # 만기 정보는 현재가 응답을 구성하는 선택 자료다. 제공하지 않은 날짜를
        # 추측하지 않고 None으로 보존하며, 입력된 값만 실제 날짜인지 확인한다.
        if expiry in (None, ""):
            expiry = None
        else:
            try:
                if not isinstance(expiry, str) or date.fromisoformat(expiry).isoformat() != expiry:
                    raise ValueError
            except ValueError:
                error(f"{prefix}.last_trade_date", "최종 거래일은 생략하거나 YYYY-MM-DD 형식의 실제 날짜로 입력하세요.")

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
            "account_id": account_id, "market": market, "exchange": exchange.strip(), "key": key,
            "name": name.strip() if isinstance(name, str) else name,
            **{field: decimal_string(value) if value is not None else None for field, value in values.items()},
            "orderable_quantity": orderable,
            "last_trade_date": expiry,
            "initial_position": initial,
            "bars": bars,
        }
        instruments.append(normalized)
        if valid_symbol:
            instruments_by_symbol[key] = normalized

    intents_raw = raw.get("intents")
    intents: list[dict] = []
    if not isinstance(intents_raw, list) or not 1 <= len(intents_raw) <= 16:
        error("intents", "진입 선언을 1~16개 입력하세요.")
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
        account_id = intent.get("account_id")
        # 이전 입력은 종목이 유일할 때만 계좌를 추론한다. 실제 계좌 사실을 조회하는 단계는 아니다.
        matches = [item for item in instruments if item["symbol"] == symbol and (account_id is None or item["account_id"] == account_id)]
        instrument = matches[0] if len(matches) == 1 else None
        key = item_key(instrument) if instrument is not None else ""
        if not isinstance(symbol, str) or instrument is None:
            error(f"{prefix}.symbol", "입력한 종목의 코드를 선택하세요.")
        elif key in intent_symbols:
            error(f"{prefix}.symbol", "진입 선언은 서로 다른 종목이어야 합니다.")
        else:
            intent_symbols.add(key)
        if side not in ("BUY", "SELL"):
            error(f"{prefix}.side", "BUY 또는 SELL을 입력하세요.")
        quantity = integer(intent.get("quantity"), f"{prefix}.quantity")
        if instrument is not None and quantity is not None and instrument["orderable_quantity"] is not None and quantity > instrument["orderable_quantity"]:
            error(f"{prefix}.quantity", "선언 수량이 입력한 주문 가능 수량을 초과합니다.")
        intents.append({"symbol": symbol, "side": side, "quantity": quantity, "account_id": instrument["account_id"] if instrument else account_id, "key": key})
    if instruments_by_symbol and intent_symbols != set(instruments_by_symbol):
        error("intents", "각 입력 종목에 대해 진입을 하나씩 선언하세요.")

    target = integer(raw.get("target_intent_index"), "target_intent_index", positive=False)
    if target is not None and target >= len(intents_raw):
        error("target_intent_index", "선언한 진입 중 장애 대상을 선택하세요.")
    # 장애 제어값은 시험 조건이다. 종목·가격·수량 등의 사용자 사실과 구분한다.
    options_raw = raw.get("fault_options", {})
    if not isinstance(options_raw, dict):
        error("fault_options", "장애 설정은 객체여야 합니다.")
        options_raw = {}
    fault_options = {}
    for field, default in (("history_delay_seconds", 3), ("acceptance_delay_seconds", 3), ("candidate_offset_seconds", 0.5)):
        value = number(options_raw.get(field, default), f"fault_options.{field}", positive=False)
        if value is not None and value <= 3600:
            fault_options[field] = float(value)
        elif value is not None:
            error(f"fault_options.{field}", "지연 시간은 3600초 이하여야 합니다.")
    count = integer(options_raw.get("candidate_count", 1), "fault_options.candidate_count")
    if count is not None and count > 20:
        error("fault_options.candidate_count", "추가 후보 수는 20개 이하여야 합니다.")
    fault_options["candidate_count"] = count
    try:
        offset = Decimal(str(options_raw.get("timestamp_offset_seconds", 0)))
        if isinstance(options_raw.get("timestamp_offset_seconds"), bool) or not offset.is_finite() or abs(offset) > 3600:
            raise InvalidOperation
        fault_options["timestamp_offset_seconds"] = float(offset)
    except (InvalidOperation, ValueError, TypeError):
        error("fault_options.timestamp_offset_seconds", "시각 차이는 -3600~3600초의 유한한 수여야 합니다.")
    precision = options_raw.get("timestamp_precision", "seconds")
    if precision not in ("seconds", "milliseconds"):
        error("fault_options.timestamp_precision", "seconds 또는 milliseconds를 선택하세요.")
    fault_options["timestamp_precision"] = precision
    if case_id == "history_visibility_delayed" and fault_options.get("history_delay_seconds", 0) <= 0:
        error("fault_options.history_delay_seconds", "조회 표시 지연은 0보다 커야 합니다.")
    if case_id == "acceptance_delayed" and fault_options.get("acceptance_delay_seconds", 0) <= 0:
        error("fault_options.acceptance_delay_seconds", "접수 지연은 0보다 커야 합니다.")
    reject_index = integer(raw.get("reject_intent_index", 1), "reject_intent_index", positive=False)
    if case_id == "second_leg_rejected_restore" and (reject_index is None or not 1 <= reject_index < len(intents)):
        error("reject_intent_index", "거절 대상은 두 번째 이후의 선언 진입이어야 합니다.")
    schedule = []
    schedule_raw = raw.get("fill_schedule", [])
    if not isinstance(schedule_raw, list) or len(schedule_raw) > 100:
        error("fill_schedule", "부분체결 계획은 최대 100개의 배열이어야 합니다.")
        schedule_raw = []
    for index, item in enumerate(schedule_raw):
        if not isinstance(item, dict):
            error(f"fill_schedule[{index}]", "체결 계획은 객체여야 합니다.")
            continue
        delay = number(item.get("after_seconds"), f"fill_schedule[{index}].after_seconds", positive=False)
        quantity = integer(item.get("quantity"), f"fill_schedule[{index}].quantity")
        if delay is not None and delay > 3600:
            error(f"fill_schedule[{index}].after_seconds", "체결 시점은 접수 후 3600초 이하여야 합니다.")
        if delay is not None and quantity is not None:
            schedule.append({"after_seconds": float(delay), "quantity": quantity})
    if target is not None and 0 <= target < len(intents) and schedule and sum(item["quantity"] for item in schedule) > (intents[target]["quantity"] or 0):
        error("fill_schedule", "부분체결 계획의 합계는 대상 진입 수량을 초과할 수 없습니다.")
    schedule.sort(key=lambda item: item["after_seconds"])
    if errors:
        return {"valid": False, "errors": errors}
    resolved = {"case_id": case_id, "title": title.strip(), **durations, "target_intent_index": target, "goal": goal, "instruments": instruments, "intents": intents, "fault_options": fault_options, "fill_schedule": schedule, "reject_intent_index": reject_index}
    summary = {
        "case_title": case["title"], "goal": goal, "instrument_count": len(instruments),
        "declared_quantities": {item_key(item): item["quantity"] for item in intents},
        "initial_positions": {item_key(item): item["initial_position"] for item in instruments},
        "quotes_mode": "static_user_input", "real_nh_calls": False,
    }
    return {"valid": True, "errors": [], "resolved": resolved, "summary": summary}
