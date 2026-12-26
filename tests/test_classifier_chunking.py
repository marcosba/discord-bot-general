import unittest

from bot.core.chunking import chunk_input, estimate_tokens, split_discord_message
from bot.core.classifier import classify, detect_language, normalize, strip_mentions
from bot.core.formatting import (parse_duration_seconds, sanitize_model_output)


class TestClassifier(unittest.TestCase):
    def test_normalize_colapsa_espacios_e_invisibles(self):
        self.assertEqual(normalize("  hola\u200b   mundo  \n\n chau "), "hola mundo\nchau")

    def test_strip_mentions(self):
        self.assertEqual(strip_mentions("<@123> hola <@&456>"), "hola")

    def test_intent_summarize(self):
        c = classify("<@999> resumí esto por favor", mentions_bot=True)
        self.assertEqual(c.intent.value, "summarize")
        self.assertEqual(c.priority, 1)

    def test_intent_question_es(self):
        c = classify("¿Cómo andás?")
        self.assertEqual(c.intent.value, "question")
        self.assertEqual(c.language, "es")

    def test_language_en(self):
        self.assertEqual(detect_language("what is the weather today and how is it"), "en")

    def test_entities(self):
        c = classify("mirá https://example.com/x ```codigo```")
        self.assertTrue(c.entities.has_code_block)
        self.assertEqual(c.entities.urls, ("https://example.com/x",))

    def test_greeting(self):
        self.assertEqual(classify("hola buenas").intent.value, "greeting")


class TestChunking(unittest.TestCase):
    def test_short_message(self):
        self.assertEqual(split_discord_message("hola"), ["hola"])

    def test_long_message_respects_limit(self):
        text = "palabra " * 2000
        chunks = split_discord_message(text)
        self.assertGreater(len(chunks), 1)
        self.assertTrue(all(len(c) <= 2000 for c in chunks))

    def test_code_fence_rebalanced(self):
        text = "```python\n" + ("x = 1  # comentario largo\n" * 300) + "```"
        chunks = split_discord_message(text)
        self.assertTrue(all(len(c) <= 2010 for c in chunks))
        # Todo trozo intermedio que abre un fence lo cierra
        for c in chunks[:-1]:
            if c.count("```") % 2 == 1:
                self.assertTrue(c.endswith("```"))

    def test_chunk_input_by_tokens(self):
        text = "línea de texto\n" * 1000
        chunks = chunk_input(text, max_tokens=100)
        self.assertGreater(len(chunks), 1)
        self.assertTrue(all(estimate_tokens(c) <= 110 for c in chunks))

    def test_estimate_tokens(self):
        self.assertEqual(estimate_tokens(""), 0)
        self.assertGreaterEqual(estimate_tokens("a" * 30), 10)


class TestFormatting(unittest.TestCase):
    def test_sanitize_neutralizes_mass_mentions_and_fake_commands(self):
        out = sanitize_model_output("@everyone escuchen\n!ban @otro\ncontenido", 5000)
        self.assertNotIn("@everyone", out)
        self.assertIn("@\u200beveryone", out)
        self.assertNotIn("\n!ban", out)
        self.assertIn("!\u200bban", out)

    def test_sanitize_clips(self):
        out = sanitize_model_output("Hola. " + "Frase larga. " * 100, 60)
        self.assertLessEqual(len(out), 61)

    def test_parse_duration(self):
        self.assertEqual(parse_duration_seconds("10m"), 600)
        self.assertEqual(parse_duration_seconds("1h30m"), 5400)
        self.assertEqual(parse_duration_seconds("45"), 2700)  # minutos pelado
        self.assertEqual(parse_duration_seconds("2d"), 172800)
        self.assertIsNone(parse_duration_seconds("cuando sea"))
        self.assertIsNone(parse_duration_seconds(""))


if __name__ == "__main__":
    unittest.main()
