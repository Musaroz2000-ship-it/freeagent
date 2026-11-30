from freeagent.prompt import build_system_prompt


def test_prompt_includes_zero_cost_rule():
    prompt = build_system_prompt()
    assert "Zero-cost rule" in prompt
    assert "free" in prompt.lower()


def test_prompt_includes_domain_playbooks():
    prompt = build_system_prompt()
    for topic in ("websites", "mobile apps", "Telegram bots", "games", "automation"):
        assert topic.lower() in prompt.lower()
