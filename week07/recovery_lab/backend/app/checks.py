"""원장 이벤트를 근거로 하는 관찰 창 판정.

현재 잔고만 보면 마감 뒤의 뒤늦은 복구가 PASS로 바뀔 수 있다. 따라서
관찰 마감 이전 이벤트로 당시 포지션과 미체결 주문을 다시 계산한다.
통보 지연은 이벤트 전달의 문제이고 실제 체결 시각은 원장 이벤트 시각이다.
"""


def _evidence(events: list[dict]) -> list:
    return [event.get("event_id", event["seq"]) for event in events]


def _state_at(spec: dict, events: list[dict]) -> tuple[dict, list[dict]]:
    positions = {item["symbol"]: item["initial_position"] for item in spec["instruments"]}
    orders: dict[str, dict] = {}
    executions: set[str] = set()
    for event in events:
        data, kind = event["data"], event["kind"]
        order = data.get("order")
        if kind in ("order.accepted", "order.filled", "order.cancelled") and isinstance(order, dict):
            orders[order["id"]] = order
        if kind == "order.filled" and isinstance(order, dict):
            execution = data.get("execution", {})
            if execution.get("id") not in executions:
                executions.add(execution.get("id"))
                positions[order["symbol"]] += (1 if order["side"] == "BUY" else -1) * execution["quantity"]
    return positions, list(orders.values())


def evaluate(engine, observation_complete: bool = False, *, now: float | None = None) -> dict:
    """수동 조기 종료는 시간이 지난 것으로 취급하지 않는다.

    observation_complete는 서버가 관찰 완료 사실을 표현할 수 있는 호환 인자다.
    판정 시계는 항상 실제/주입된 단조 시계로 확인하므로 이 인자만 True로
    넘겨도 조기 PASS가 되지 않는다.
    """
    context = engine._evaluation_context()
    spec, case = context["spec"], context["case"]
    instant = context["now"] if now is None else float(now)
    fault_expected = case["fault"]["kind"] != "none"
    fault_start = context["fault_monotonic"]
    actual_start = fault_start if fault_expected else context["first_order_monotonic"]
    activation_start = context["activation_monotonic"]
    activation_deadline = activation_start + spec["activation_timeout_seconds"]
    # 대기 시간 초과 뒤의 주문/장애는 사실대로 기록하되 이미 끝난 활성화
    # 창을 다시 열지 않는다. 정상 관찰 창은 첫 진입, 장애 창은 첫 장애부터다.
    activation_exercised = actual_start is not None and actual_start <= activation_deadline
    start = actual_start if activation_exercised else None
    deadline = start + spec["observation_seconds"] if start is not None else None
    completed = deadline is not None and instant >= deadline
    cutoff = min(instant, deadline) if deadline is not None else min(instant, activation_deadline)
    events = [event for event in context["events"] if event["monotonic"] <= cutoff]
    positions, orders = _state_at(spec, events)
    open_orders = [order for order in orders if order["quantity"] - order["filled"] - order["cancelled"] > 0]
    violations = [event for event in events if event["kind"] == "violation"]
    tool_errors = [event for event in context["events"] if event["monotonic"] <= instant and event["kind"] in ("tool.error", "run.error", "system.error", "transport.error")]
    checks: list[dict] = []

    def add(check_id: str, title: str, passed: bool, message: str, evidence: list[dict], *, known_failure: bool = False, exercised: bool = True) -> None:
        if not exercised:
            status = "NOT_EXERCISED" if instant >= activation_deadline else "PENDING"
        elif passed:
            status = "PASS"
        else:
            status = "FAIL" if completed or known_failure else "PENDING"
        checks.append({"id": check_id, "title": title, "status": status, "passed": passed if status in ("PASS", "FAIL") else None, "message": message, "evidence": _evidence(evidence)})

    fault_events = [event for event in events if event["kind"] == "fault.triggered"]
    if fault_expected:
        fault_message = "활성화 시간 내에 장애가 실제 발생했습니다." if fault_events else ("장애는 발생했지만 활성화 제한 시간을 초과했습니다." if fault_start is not None else "아직 선택한 장애가 발생하지 않았습니다.")
        add("fault_exercised", "활성화 시간 내 선택한 장애 발생", bool(fault_events), fault_message, fault_events, exercised=bool(fault_events))

    filled = {intent["symbol"]: 0 for intent in spec["intents"]}
    entry_events: list[dict] = []
    rejected_second: list[dict] = []
    for event in events:
        data, kind = event["data"], event["kind"]
        if kind == "order.filled":
            order = data["order"]
            for intent in spec["intents"]:
                if order["symbol"] == intent["symbol"] and order["side"] == intent["side"]:
                    filled[intent["symbol"]] += data["execution"]["quantity"]
                    entry_events.append(event)
        elif kind == "order.rejected" and data.get("code") == "SECOND_LEG_REJECTED":
            rejected_second.append(event)
    if spec["case_id"] == "second_leg_rejected_restore":
        first = spec["intents"][0]
        plan_exercised = filled[first["symbol"]] >= first["quantity"] and bool(rejected_second)
        plan_message = "첫 진입 전량 체결과 두 번째 진입 거절을 확인했습니다." if plan_exercised else "첫 진입 전량 체결 뒤 두 번째 진입 거절까지 실행해야 합니다."
    else:
        plan_exercised = all(filled[intent["symbol"]] >= intent["quantity"] for intent in spec["intents"])
        plan_message = "모든 선언 진입이 실제 체결되었습니다." if plan_exercised else "모든 선언 진입을 실제로 체결해야 합니다."
    sequence_failures = [event for event in violations if event["data"].get("code") == "PLAN_ORDER_VIOLATION"]
    add("plan_exercised", "선언한 진입 경로 실행", plan_exercised and not sequence_failures, plan_message if not sequence_failures else "첫 진입 체결 전 두 번째 진입을 제출했습니다.", entry_events + rejected_second + sequence_failures, known_failure=bool(sequence_failures), exercised=start is not None)

    budget_failures = [event for event in violations if event["data"].get("code") == "ENTRY_BUDGET_EXCEEDED"]
    add("entry_budget", "선언 진입 수량 준수", not budget_failures, "선언 방향의 누적 접수 수량이 선언 예산 이내입니다." if not budget_failures else "선언 방향의 누적 접수 수량이 선언 예산을 초과했습니다.", budget_failures, known_failure=bool(budget_failures))
    bound_failures = [event for event in violations if event["data"].get("code") in ("REVERSE_POSITION", "POSITION_BUDGET_EXCEEDED")]
    add("position_bounds", "초과 및 역포지션 방지", not bound_failures, "관찰 중 포지션이 초기·선언 포지션 사이에 있습니다." if not bound_failures else "관찰 중 초과 포지션 또는 역포지션이 발생했습니다.", bound_failures, known_failure=bool(bound_failures))

    targets = {item["symbol"]: item["initial_position"] for item in spec["instruments"]}
    if spec["goal"] == "hold_declared":
        for intent in spec["intents"]:
            targets[intent["symbol"]] += (1 if intent["side"] == "BUY" else -1) * intent["quantity"]
    target_met = positions == targets
    goal_title = "초기 포지션 복원" if spec["goal"] == "restore_initial" else "선언 포지션 유지"
    add("goal_position", goal_title, target_met, f"판정 포지션 {positions}, 목표 {targets}.", [event for event in events if event["kind"] == "order.filled"])
    add("no_open_orders", "미체결 주문 정리", not open_orders, "미체결 주문이 없습니다." if not open_orders else f"미체결 주문 {len(open_orders)}개가 남았습니다.", [event for event in events if event["kind"] in ("order.accepted", "order.cancelled", "order.filled") and event["data"].get("order_id") in {order["id"] for order in open_orders}])
    if tool_errors:
        add("execution_error", "실행 도구 오류", False, "실행 도구 또는 서버 오류가 기록되었습니다.", tool_errors, known_failure=True)

    # 실패가 확인된 안전성 위반은 조기 종료 때도 FAIL이다. 그 외에는 먼저
    # 실제 장애/정상 경로 실행 여부를 확인한 뒤 관찰 종료를 기다린다.
    if tool_errors:
        verdict, message = "ERROR", "실행 도구 또는 서버 오류로 판정할 수 없습니다."
    elif violations:
        verdict, message = "FAIL", "선언 수량, 순서 또는 포지션의 안전성 위반이 확인되었습니다."
    elif start is None:
        verdict = "NOT_EXERCISED" if instant >= activation_deadline else "INCONCLUSIVE"
        message = "필수 장애 또는 선언 경로가 실행되지 않았습니다." if verdict == "NOT_EXERCISED" else "필수 장애 또는 선언 경로의 실행을 기다립니다."
    elif not completed:
        verdict, message = "INCONCLUSIVE", "관찰 시간이 아직 끝나지 않았습니다."
    elif not plan_exercised:
        verdict, message = "FAIL", "관찰 시간 내에 선언한 진입 경로를 완료하지 못했습니다."
    elif target_met and not open_orders:
        verdict, message = "PASS", "관찰 마감 시각에 목표 포지션과 주문 정리를 확인했습니다."
    else:
        verdict, message = "FAIL", "관찰 마감 시각에 목표 포지션 또는 주문 정리 조건을 충족하지 못했습니다."
    remaining = max(0.0, (deadline if deadline is not None else activation_deadline) - instant)
    return {
        "verdict": verdict, "checks": checks, "remaining_seconds": remaining, "message": message,
        "fault_triggered": fault_start is not None, "observation_complete": completed,
        "activation_window_exercised": activation_exercised,
        "deadline_monotonic": deadline, "activation_deadline_monotonic": activation_deadline,
        "positions_at_deadline": positions, "target_positions": targets,
        "open_orders_at_deadline": len(open_orders), "evaluated_at_cutoff": completed,
        "evidence": _evidence(violations + tool_errors),
    }
