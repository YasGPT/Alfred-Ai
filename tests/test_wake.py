"""Tests for wake-phrase detection (greeting + fuzzy name matching)."""

import wake


class TestWakePositives:
    def test_hey_alfred(self):
        m, rem = wake.detect_wake("hey alfred")
        assert m and rem == ""

    def test_hey_alfie(self):
        m, _ = wake.detect_wake("hey alfie")
        assert m

    def test_okay_alfred_with_command(self):
        m, rem = wake.detect_wake("okay alfred what time is it")
        assert m and rem == "what time is it"

    def test_hey_elfred_mishearing(self):
        m, _ = wake.detect_wake("hey elfred")
        assert m

    def test_hello_alfred(self):
        m, rem = wake.detect_wake("hello alfred what time is it")
        assert m and rem == "what time is it"

    def test_hello_alone_still_negative(self):
        # "hello" is a greeting but needs a name after it.
        m, _ = wake.detect_wake("hello")
        assert not m

    def test_fuzzy_variant(self):
        # "alferd" isn't a listed variant — fuzzy match should catch it.
        m, _ = wake.detect_wake("hey alferd")
        assert m

    def test_punctuation_and_case(self):
        m, rem = wake.detect_wake("Hey, ALFRED! What's the weather")
        assert m

    def test_bare_name_in_session(self):
        m, rem = wake.detect_wake("alfie", session_active=True)
        assert m and rem == ""

    def test_greeting_name_in_session_with_command(self):
        m, rem = wake.detect_wake("yo alfred open notepad", session_active=True)
        assert m and rem == "open notepad"


class TestWakeNegatives:
    def test_alfredo_sauce_no_greeting(self):
        m, _ = wake.detect_wake("alfredo sauce is good")
        assert not m

    def test_hello_alone(self):
        m, _ = wake.detect_wake("hello")
        assert not m

    def test_brother_named_alfred(self):
        m, _ = wake.detect_wake("my brother is called alfred")
        assert not m

    def test_bare_name_outside_session(self):
        m, _ = wake.detect_wake("alfie")
        assert not m

    def test_bare_name_with_command_outside_session(self):
        # No greeting → not a wake phrase, even though it starts with the name.
        m, _ = wake.detect_wake("alfie what's the time")
        assert not m

    def test_alfredo_sauce_in_session(self):
        # Name-like first word + extra words is not a bare-name wake.
        m, _ = wake.detect_wake("alfredo sauce is good", session_active=True)
        assert not m

    def test_random_speech(self):
        m, _ = wake.detect_wake("the quick brown fox jumps over")
        assert not m

    def test_empty(self):
        m, _ = wake.detect_wake("")
        assert not m
