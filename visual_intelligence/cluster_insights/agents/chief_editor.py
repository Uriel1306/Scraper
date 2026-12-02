"""Agent 3b - Chief Hebrew Editor: ONE call. Turns the (already verified) cross-domain comparison into the final synthesis and the
architecture guide in clear Hebrew. It adds no new facts: it only explains and organizes what the earlier stages established."""

from typing import Any, Optional

from visual_intelligence.cluster_insights.agents.prompts import assemble_prompt
from visual_intelligence.cluster_insights.agents.schemas import ChiefEditorOutput
from visual_intelligence.cluster_insights.llm.structured_agent_call import AgentRunContext


def build_editor_prompt(cross_domain: dict[str, Any], domain_iron_rules: dict[str, list[str]], caveats: list[str]) -> tuple[str, str]:
    instructions = (
        "TASK: you are the chief editor. From the verified cross-domain comparison and the vertical iron rules below write (1) a flowing "
        "narrative that explains, from first principles, how the verticals differ and why; (2) an architecture guide: for each vertical "
        "how a site should be built (what is mandatory, what is optional, in which order and why); (3) 8-12 universal iron laws. "
        "Add NO new facts: use only what the data states; for figures keep the numbers exactly as they appear in the data, and when "
        "something is not in the data write 'לא קיים בנתונים'."
    )
    payload = {"cross_domain_comparison": cross_domain, "vertical_iron_rules": domain_iron_rules, "known_data_caveats": caveats}
    return assemble_prompt(instructions, payload)


def run_chief_editor(context: AgentRunContext, cross_domain: dict[str, Any], domain_iron_rules: dict[str, list[str]], caveats: list[str]) -> tuple[Optional[ChiefEditorOutput], str]:
    prompt_text, payload_text = build_editor_prompt(cross_domain, domain_iron_rules, caveats)
    output = context.run_agent("chief_editor", "עריכה וסינתזה סופית בעברית", prompt_text, ChiefEditorOutput)
    return output, payload_text
