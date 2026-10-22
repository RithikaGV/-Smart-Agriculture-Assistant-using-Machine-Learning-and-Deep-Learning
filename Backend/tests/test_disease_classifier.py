import unittest
from pathlib import Path

import numpy as np

from app.ml.disease_classifier import confidence_threshold, display_class_name, split_samples


class TestDiseaseClassifierHelpers(unittest.TestCase):
    def test_display_class_name_handles_crop_aliases_and_healthy_labels(self):
        self.assertEqual(
            display_class_name("Stawberry/Strawberry___healthy"),
            ("Strawberry", "Healthy Leaf", "Strawberry - Healthy Leaf"),
        )
        self.assertEqual(
            display_class_name("Tomato/Tomato___Early_blight"),
            ("Tomato", "Early Blight", "Tomato - Early Blight"),
        )

    def test_split_samples_keeps_each_class_in_all_splits_without_overlap(self):
        samples = {
            "CropA/Healthy": [Path(f"a-{index}.jpg") for index in range(10)],
            "CropB/Blight": [Path(f"b-{index}.jpg") for index in range(80)],
        }

        train, validation, test, labels = split_samples(samples, seed=42)

        self.assertEqual(labels, ["CropA/Healthy", "CropB/Blight"])
        self.assertEqual(len({path for path, _ in train + validation + test}), 90)
        for class_index in range(len(labels)):
            self.assertIn(class_index, {label for _, label in train})
            self.assertIn(class_index, {label for _, label in validation})
            self.assertIn(class_index, {label for _, label in test})

    def test_training_cap_keeps_all_validation_and_test_samples(self):
        samples = {
            "Crop/Blight": [Path(f"image-{index}.jpg") for index in range(30)],
        }

        full_train, validation, test, _ = split_samples(samples, seed=42)
        capped_train, capped_validation, capped_test, _ = split_samples(
            samples, seed=42, max_train_per_class=5
        )

        self.assertEqual(len(capped_train), 5)
        self.assertEqual(capped_validation, validation)
        self.assertEqual(capped_test, test)
        self.assertEqual(len(full_train), 22)

    def test_confidence_threshold_rejects_low_precision_predictions(self):
        probabilities = np.array([[0.95, 0.05]] * 80 + [[0.70, 0.30]] * 20)
        labels = np.array([0] * 80 + [1] * 20)

        threshold, precision, coverage = confidence_threshold(probabilities, labels)

        self.assertAlmostEqual(threshold, 0.95)
        self.assertEqual(precision, 1.0)
        self.assertAlmostEqual(coverage, 0.8)


if __name__ == "__main__":
    unittest.main()