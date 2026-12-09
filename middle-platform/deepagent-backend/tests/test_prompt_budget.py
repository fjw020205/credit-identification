"""问答 Agent 提示词预算与工具保留的回归守卫。"""

import agent


def test_system_prompt_stays_compact():
    assert len(agent.SYSTEM_PROMPT) <= 1200
    for phrase in ("禁止虚构字段值", "页码", "打码", "parent_text"):
        assert phrase in agent.SYSTEM_PROMPT


def test_business_tools_kept_builtin_tools_excluded():
    business_tools = {
        tool.name
        for tool in (
            agent.get_job_status,
            agent.get_report_fields,
            agent.get_report_details,
            agent.list_uncertain_fields,
            agent.search_report,
            agent.search_validated_samples,
        )
    }
    assert business_tools == {
        "get_job_status",
        "get_report_fields",
        "get_report_details",
        "list_uncertain_fields",
        "search_report",
        "search_validated_samples",
    }
    # 内置文件/子 Agent 工具只用于降 token，不能误伤业务工具
    assert not (agent._BUILTIN_TOOL_NAMES & business_tools)
