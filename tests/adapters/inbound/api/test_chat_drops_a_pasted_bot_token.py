"""A Telegram bot token pasted into the chat instead of the Apps page (specs/038, edge cases): it is gone before the turn is queued, so no store, trace or model has it."""
from app.adapters.inbound.api.schemas import ChatRequest

TOKEN = "123456789" + ":AAHfakebottokenabcdefghijklmnopqrstu"


def test_the_token_is_taken_out_of_what_the_person_typed():
    request = ChatRequest(message=f"Connect my bot, its token is {TOKEN}. Then say hello.")

    assert request.message == "Connect my bot, its token is [Telegram bot token removed]. Then say hello."


def test_other_words_are_left_as_they_were_typed():
    typed = "At 10:30 set token=abc, password: hunter2, id 123456789:short"
    assert ChatRequest(message=typed).message == typed
