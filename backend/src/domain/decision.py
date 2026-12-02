"""Handoff criterion for 剧场帘幕巡检异常定位."""


RULE = {"metric": 'baseline_two_component_share', "operator": '>=', "threshold": 0.85,
        "success_action": 'publish_curtain_spot_checks', "fallback_action": 'repeat_curtain_channel_sweep'}


def handoff(result):
    value = result["metrics"][RULE["metric"]]
    eligible = value >= RULE["threshold"]
    return {
        **RULE, "observed": value, "eligible": eligible,
        "action": RULE["success_action"] if eligible else RULE["fallback_action"],
        "review_ids": [row["id"] for row in result["records"] if row["review"]],
    }
