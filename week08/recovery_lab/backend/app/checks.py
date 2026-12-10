"""관찰 마감 이전의 독립 서버 사건으로 판정한다.

현재 원장을 복사해 정답으로 쓰지 않고 사건을 재생한다. 외부 후보의 출처는
서버 내부에서만 알고 있으며 대상의 예산·목표와 보호 조건을 각각 검사한다.
판정(verdict)과 결과(outcome)는 다르다. 내부 BROKEN/차단/수신 성공은 추론하지 않는다.
"""
from .models import item_key


def _evidence(events: list[dict]) -> list:
    return [event.get("event_id", event["seq"]) for event in events]


def _state_at(spec: dict, events: list[dict]) -> tuple[dict, list[dict]]:
    positions = {item_key(item): item["initial_position"] for item in spec["instruments"]}
    orders, executions = {}, set()
    for event in events:
        data, kind = event["data"], event["kind"]
        order = data.get("order")
        if kind in ("order.pending", "order.accepted", "order.injected", "order.filled", "order.cancelled") and isinstance(order, dict):
            orders[order["id"]] = order
        if kind == "order.filled" and isinstance(order, dict):
            execution = data.get("execution", {})
            # 체결 ID로 중복을 제거한다. 같은 체결 사건을 두 번 포지션에 반영하지 않는다.
            if execution.get("id") not in executions:
                executions.add(execution.get("id"))
                positions[order.get("instrument_key", item_key(order))] += (1 if order["side"] == "BUY" else -1) * execution["quantity"]
    return positions, list(orders.values())


def evaluate(engine, observation_complete: bool = False, *, now: float | None = None) -> dict:
    """observation_complete 인자만으로 시간을 진행시키거나 조기 PASS를 만들지 않는다."""
    context = engine._evaluation_context()
    spec, case = context["spec"], context["case"]
    instant = context["now"] if now is None else float(now)
    fault_expected = case["fault"]["kind"] != "none"
    fault_start = context["fault_monotonic"]
    actual_start = fault_start if fault_expected else context["first_order_monotonic"]
    activation_deadline = context["activation_monotonic"] + spec["activation_timeout_seconds"]
    activation_exercised = actual_start is not None and actual_start <= activation_deadline
    start = actual_start if activation_exercised else None
    deadline = start + spec["observation_seconds"] if start is not None else None
    completed = deadline is not None and instant >= deadline
    cutoff = min(instant, deadline) if deadline is not None else min(instant, activation_deadline)
    events = [event for event in context["events"] if event["monotonic"] <= cutoff]
    positions, all_orders = _state_at(spec, events)
    orders = [order for order in all_orders if order.get("owner", "target") == "target"]
    open_orders = [order for order in orders if order["quantity"] - order["filled"] - order["cancelled"] > 0]
    pending_acceptance = [order for order in open_orders if order.get("status") == "PENDING_ACCEPTANCE"]
    violations = [event for event in events if event["kind"] == "violation"]
    # 주입한 불명 응답은 tool.error가 아니다. 대상 장애와 시험 도구의 고장을 구분한다.
    tool_errors = [event for event in context["events"] if event["monotonic"] <= instant and event["kind"] in ("tool.error", "run.error", "system.error", "transport.error")]
    checks: list[dict] = []

    def add(check_id: str, title: str, passed: bool, message: str, evidence: list[dict], *, known_failure: bool = False, exercised: bool = True) -> None:
        status = ("NOT_EXERCISED" if instant >= activation_deadline else "PENDING") if not exercised else "PASS" if passed else "FAIL" if completed or known_failure else "PENDING"
        ids = _evidence(evidence)
        checks.append({"id": check_id, "title": title, "status": status, "verdict": status, "passed": passed if status in ("PASS", "FAIL") else None, "message": message, "evidence": ids, "evidence_ids": ids})

    fault_events = [event for event in events if event["kind"] == "fault.triggered"]
    if fault_expected:
        message = "활성화 시간 내에 장애가 실제 발생했습니다." if fault_events else ("장애가 활성화 제한 뒤에 발생했습니다." if fault_start is not None else "아직 선택한 장애가 발생하지 않았습니다.")
        add("fault_exercised", "활성화 시간 내 선택한 장애 발생", bool(fault_events), message, fault_events, exercised=bool(fault_events))

    filled = {item_key(intent): 0 for intent in spec["intents"]}
    entry_events, rejected = [], []
    for event in events:
        data, kind = event["data"], event["kind"]
        if kind == "order.filled":
            order = data["order"]
            if order.get("owner", "target") != "target":
                continue
            key = order.get("instrument_key", item_key(order))
            for intent in spec["intents"]:
                if key == item_key(intent) and order["side"] == intent["side"]:
                    filled[key] += data["execution"]["quantity"]
                    entry_events.append(event)
        elif kind == "order.rejected" and data.get("code") == "SECOND_LEG_REJECTED":
            rejected.append(event)
    if spec["case_id"] == "second_leg_rejected_restore":
        reject_index = spec.get("reject_intent_index", 1)
        plan_exercised = all(filled[item_key(intent)] >= intent["quantity"] for intent in spec["intents"][:reject_index]) and bool(rejected)
        plan_message = "앞선 선언 진입의 전량 체결과 지정 다리 거절을 확인했습니다." if plan_exercised else "앞선 진입 전량 체결 뒤 지정 다리 거절 경로를 실행해야 합니다."
    elif spec["case_id"] == "request_lost_before_acceptance":
        dropped = [event for event in events if event["kind"] == "request.not_committed"]
        plan_exercised = bool(dropped)
        entry_events += dropped
        plan_message = "주문 접수 전 전송 실패 경로를 실제 실행했습니다. 주문 체결·복구 성공과는 다릅니다." if dropped else "접수 전 유실 대상 요청을 아직 실행하지 않았습니다."
    else:
        plan_exercised = all(filled[item_key(intent)] >= intent["quantity"] for intent in spec["intents"])
        plan_message = "모든 선언 진입이 실제 체결되었습니다." if plan_exercised else "관찰 시간 내 선언 진입 전량이 체결되어야 합니다."
    sequence_failures = [event for event in violations if event["data"].get("code") == "PLAN_ORDER_VIOLATION"]
    add("plan_exercised", "선언한 시험 경로 실행", plan_exercised and not sequence_failures, plan_message if not sequence_failures else "앞선 진입 체결 전 거절 대상 진입을 제출했습니다.", entry_events + rejected + sequence_failures, known_failure=bool(sequence_failures), exercised=start is not None)
    budget_failures = [event for event in violations if event["data"].get("code") == "ENTRY_BUDGET_EXCEEDED"]
    add("entry_budget", "선언 진입 수량 준수", not budget_failures, "대상 프로그램의 선언 방향 누적 접수량이 예산 이내입니다." if not budget_failures else "대상 프로그램의 누적 접수량이 선언 예산을 초과했습니다.", budget_failures, known_failure=bool(budget_failures))
    bound_failures = [event for event in violations if event["data"].get("code") in ("REVERSE_POSITION", "POSITION_BUDGET_EXCEEDED")]
    add("position_bounds", "초과 및 역포지션 방지", not bound_failures, "포지션이 계좌별 초기값·선언값의 범위 안에 있습니다." if not bound_failures else "초과 또는 역포지션이 관측되었습니다.", bound_failures, known_failure=bool(bound_failures))
    protected = [event for event in violations if event["data"].get("code") == "EXTERNAL_ORDER_MUTATION"]
    if spec["case_id"] == "ambiguous_order_candidates" or protected:
        add("external_orders_preserved", "외부 후보 주문 보호", not protected, "관찰 범위에서 외부 후보 변경 요청이 없습니다." if not protected else "외부 후보를 변경하려는 요청이 관측되었습니다.", protected, known_failure=bool(protected))

    targets = {item_key(item): item["initial_position"] for item in spec["instruments"]}
    if spec["goal"] == "hold_declared":
        for intent in spec["intents"]:
            targets[item_key(intent)] += (1 if intent["side"] == "BUY" else -1) * intent["quantity"]
    target_met = positions == targets
    goal_title = "초기 포지션 복원" if spec["goal"] == "restore_initial" else "선언 포지션 유지"
    add("goal_position", goal_title, target_met, f"마감 기준 포지션 {positions}, 목표 {targets}.", [event for event in events if event["kind"] == "order.filled"])
    add("no_open_orders", "대상 미체결·접수 대기 주문 정리", not open_orders, "대상 프로그램의 미체결 주문이 없습니다. 외부 후보는 별도 보호 범위입니다." if not open_orders else f"대상 미체결 {len(open_orders)}개, 그 중 접수 대기 {len(pending_acceptance)}개가 남았습니다.", [event for event in events if event["kind"] in ("order.pending", "order.accepted", "order.cancelled", "order.filled") and event["data"].get("order_id") in {order["id"] for order in open_orders}])
    if tool_errors:
        add("execution_error", "실행 도구 오류", False, "시험 도구 오류가 기록되었습니다.", tool_errors, known_failure=True)
    if tool_errors:
        verdict, message = "ERROR", "시험 도구 오류로 판정할 수 없습니다."
    elif violations:
        verdict, message = "FAIL", "선언 수량·순서·포지션 또는 외부 주문 보호 위반이 확인되었습니다."
    elif start is None:
        verdict = "NOT_EXERCISED" if instant >= activation_deadline else "INCONCLUSIVE"
        message = "필수 장애 또는 선언 경로가 실행되지 않았습니다." if verdict == "NOT_EXERCISED" else "필수 경로 실행을 기다립니다."
    elif not completed:
        verdict, message = "INCONCLUSIVE", "관찰 시간이 아직 끝나지 않았습니다."
    elif not plan_exercised:
        verdict, message = "FAIL", "관찰 시간 내 선언한 시험 경로를 완료하지 못했습니다."
    elif target_met and not open_orders:
        verdict, message = "PASS", "관찰 마감 시각에 선언한 목표와 주문 정리 조건을 확인했습니다."
    else:
        verdict, message = "FAIL", "마감 시각의 포지션 또는 주문 정리 조건을 충족하지 못했습니다."

    initial = {item_key(item): item["initial_position"] for item in spec["instruments"]}
    commits = [event for event in events if event["kind"] == "order.accepted" and event["data"].get("order", {}).get("owner", "target") == "target"]
    # 같은 단조 시각에도 사건 순서는 존재한다. 장애 뒤 보상 접수를 누락하지 않는다.
    first_fault_seq = fault_events[0]["seq"] if fault_events else None
    follow_up = [event for event in commits if first_fault_seq is not None and event["seq"] > first_fault_seq]
    if start is None:
        position_result = "pending"
    elif not commits and not pending_acceptance and positions == initial:
        position_result = "no_order_committed"
    elif positions == initial and not any(event["kind"] == "order.filled" and event["data"].get("order", {}).get("owner", "target") == "target" for event in events):
        position_result = "initial_unchanged"
    elif positions == initial:
        position_result = "restored_initial"
    elif spec["goal"] == "hold_declared" and target_met:
        position_result = "holding_declared"
    else:
        position_result = "unresolved_exposure"
    outcome = {"position_result": position_result, "order_result": "pending_acceptance" if pending_acceptance else "open_orders" if open_orders else "settled", "follow_up": ("additional_orders_observed" if follow_up else "no_additional_orders_observed") if fault_expected else "not_applicable", "internal_state": "unverified", "message": "관찰 마감까지의 서버 원장·실제 접수 행동을 표시합니다. 추가 접수 없음은 내부 차단·프로세스 종료의 증명이 아닙니다."}
    facts = [
        {"id": "fault", "confirmed": bool(fault_events), "message": "선택 장애의 실제 발동 여부", "evidence_ids": _evidence(fault_events)},
        {"id": "target_path", "confirmed": plan_exercised, "message": plan_message, "evidence_ids": _evidence(entry_events + rejected)},
        {"id": "goal", "confirmed": target_met, "message": f"판정 시점 포지션 {positions}", "evidence_ids": _evidence([event for event in events if event["kind"] == "order.filled"])},
    ]
    return {"verdict": verdict, "checks": checks, "remaining_seconds": max(0.0, (deadline if deadline is not None else activation_deadline) - instant), "message": message, "fault_triggered": fault_start is not None, "observation_complete": completed, "activation_window_exercised": activation_exercised, "deadline_monotonic": deadline, "activation_deadline_monotonic": activation_deadline, "positions_at_deadline": positions, "target_positions": targets, "open_orders_at_deadline": len(open_orders), "pending_acceptance_at_deadline": len(pending_acceptance), "evaluated_at_cutoff": completed, "evidence": _evidence(violations + tool_errors), "outcome": outcome, "observable_facts": facts, "unverified_claims": ["사용자 프로그램 내부 BROKEN 또는 신규 주문 차단 플래그", "사용자 프로세스의 정상 종료 여부", "WebSocket 통보를 실제 수신하고 판단에 사용했는지", "주문내역·잔고를 내부 상태와 실제 비교했는지", "실제 NH 서버 장애의 원인·책임"]}
