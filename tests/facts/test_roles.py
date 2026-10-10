from now_spinning.facts.roles import CreditRole, listed_role


def test_a_role_is_found_whatever_its_case_and_spelled_as_listed() -> None:
    assert listed_role("lead vocals") == CreditRole("Lead Vocals", "Vocals")


def test_a_role_the_list_lacks_is_not_found() -> None:
    assert listed_role("Kazoo Wrangler") is None
