from salience.base.plain import without_commands


def test_only_a_sentence_with_a_command_goes() -> None:
    said = "Nobody confirmed that our content base doubled in a year. Look at it with “content base video show 12”. Then go on."
    assert without_commands(said) == "Nobody confirmed that our content base doubled in a year. Then go on."
