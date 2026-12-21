from cost_guard.detection.models import DetectionReport, Finding
from cost_guard.remediation.audit import audit_rows
from cost_guard.remediation.executor import plan_actions
from cost_guard.remediation.policy import Policy, default_policies


def _report(findings):
    return DetectionReport(lookback_days=30, generated_at="2026-12-20T00:00:00+00:00", findings=findings)


def _finding(rule_id="classic_cluster_idle", resource="cluster-1", status="fired"):
    return Finding(
        rule_id=rule_id,
        workload="classic_interactive_cluster",
        resource=resource,
        status=status,
        severity="medium",
        evidence="idle",
        estimated_impact="unknown",
        recommended_action="terminate",
        detail="",
        next_step="",
    )


def test_default_policies_are_valid_and_dry_run():
    for policy in default_policies():
        assert policy.mode == "dry_run"
    terminate = [p for p in default_policies() if p.action == "terminate"]
    assert len(terminate) == 1
    assert terminate[0].rule_id == "classic_cluster_idle"
    assert terminate[0].allowlist == ()


def test_terminate_requires_allowlist():
    actions = plan_actions(_report([_finding()]))
    assert len(actions) == 1
    assert actions[0].status == "blocked_not_allowlisted"


def test_allowlisted_termination_stays_dry_run():
    policies = (
        Policy(id="p", rule_id="classic_cluster_idle", action="terminate", mode="dry_run", allowlist=("cluster-1",)),
    )
    actions = plan_actions(_report([_finding()]), policies)
    assert actions[0].status == "planned_dry_run"
    assert "No API call was made" in actions[0].reason


def test_execute_mode_is_blocked():
    policies = (
        Policy(id="p", rule_id="classic_cluster_idle", action="terminate", mode="execute", allowlist=("cluster-1",)),
    )
    actions = plan_actions(_report([_finding()]), policies)
    assert actions[0].status == "blocked_execution_disabled"


def test_review_policies_are_advisory():
    actions = plan_actions(_report([_finding(rule_id="sql_expensive_queries", resource="s1")]))
    assert actions[0].status == "advisory"


def test_disabled_policy_blocks_action():
    policies = (Policy(id="p", rule_id="classic_cluster_idle", enabled=False),)
    actions = plan_actions(_report([_finding()]), policies)
    assert actions[0].status == "no_policy"


def test_unmatched_rule_has_no_action():
    actions = plan_actions(_report([_finding(rule_id="mystery_rule")]))
    assert actions[0].status == "no_policy"


def test_only_fired_findings_reach_remediation():
    actions = plan_actions(_report([_finding(status="not_fired")]))
    assert actions == []


def test_audit_trail_records_every_planned_action():
    actions = plan_actions(_report([_finding(), _finding(rule_id="sql_expensive_queries", resource="s1")]))
    audit = audit_rows(actions, generated_at="2026-12-20T00:00:00+00:00")
    assert len(audit) == len(actions)
    assert audit[0].result in {"blocked_not_allowlisted", "advisory", "planned_dry_run"}
    assert audit[0].recorded_at == "2026-12-20T00:00:00+00:00"


def test_policy_rejects_unknown_action_and_mode():
    for bad in ("delete", "", "TERMINATE"):
        try:
            Policy(id="bad", rule_id="r", action=bad).validate()
        except ValueError:
            continue
        raise AssertionError(f"{bad!r} should have been rejected")


def test_new_de_workload_rules_have_default_policies():
    policy_rules = {policy.rule_id for policy in default_policies()}
    for rule in (
        "job_dbu_spike",
        "pipeline_daily_spike",
        "cluster_no_auto_termination",
        "warehouse_no_auto_stop",
        "sql_scan_heavy_queries",
    ):
        assert rule in policy_rules, rule
