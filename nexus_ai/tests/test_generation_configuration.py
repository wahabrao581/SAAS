import asyncio
import unittest

from pydantic import ValidationError

from apps.prompting.schemas import GenerationSettingsSchema
from apps.prompting.services import _clip_credit_estimate, _split_prompt
from apps.providers.schemas import GenerationModelConfiguration


class GenerationConfigurationTests(unittest.TestCase):
    def test_auto_split_treats_unmarked_lines_as_scenes(self):
        self.assertEqual(
            _split_prompt("Opening shot\nA close-up\nFinal shot", "auto"),
            ["Opening shot", "A close-up", "Final shot"],
        )

    def test_model_configuration_rejects_non_http_base_urls(self):
        with self.assertRaises(ValidationError):
            GenerationModelConfiguration(
                id="unsafe",
                name="Unsafe model",
                base_url="file:///etc/passwd",
            )

    def test_model_specific_settings_survive_schema_validation(self):
        settings = GenerationSettingsSchema.model_validate({
            "duration_seconds": 10,
            "language": "Hindi",
            "sampler": "euler",
        })
        self.assertEqual(settings.model_dump()["language"], "Hindi")
        self.assertEqual(settings.model_dump()["sampler"], "euler")

    def test_credit_estimate_uses_eleven_credits_per_output_second(self):
        estimate = asyncio.run(_clip_credit_estimate(60))
        self.assertEqual(str(estimate), "660.0000")


if __name__ == "__main__":
    unittest.main()
