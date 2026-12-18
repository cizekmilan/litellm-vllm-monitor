import unittest

from app import (
    _default_metrics_url,
    _metric_values,
    _metric_sum,
    _metric_percentage,
    _targets_from_rows,
)


class CapacityParsingTests(unittest.TestCase):
    def test_metric_values_support_labels_and_comments(self) -> None:
        metrics = _metric_values(
            "# HELP vllm_num_requests_running Running\n"
            "vllm:num_requests_running{engine=\"0\"} 2\n"
            "vllm:num_requests_running{engine=\"1\"} 3 123\n"
        )
        self.assertEqual(metrics["vllm:num_requests_running"], (2.0, 3.0))
        self.assertEqual(_metric_sum(metrics, ("vllm:num_requests_running",)), 5.0)

    def test_preemption_metric_is_read_as_total(self) -> None:
        metrics = _metric_values("vllm:num_preemptions_total 3\n")
        self.assertEqual(_metric_sum(metrics, ("vllm:num_preemptions_total",)), 3.0)

    def test_cache_usage_ratio_is_converted_to_percentage(self) -> None:
        metrics = _metric_values("vllm:kv_cache_usage_perc 0.37\n")
        self.assertEqual(_metric_percentage(metrics, ("vllm:kv_cache_usage_perc",)), 37.0)

    def test_cache_usage_percentage_is_not_scaled_twice(self) -> None:
        metrics = _metric_values("vllm:kv_cache_usage_perc 37\n")
        self.assertEqual(_metric_percentage(metrics, ("vllm:kv_cache_usage_perc",)), 37.0)

    def test_ttft_sum_and_count_are_available_for_interval_average(self) -> None:
        metrics = _metric_values(
            "vllm:time_to_first_token_seconds_sum 1.8\n"
            "vllm:time_to_first_token_seconds_count 9\n"
        )
        self.assertEqual(_metric_sum(metrics, ("vllm:time_to_first_token_seconds_sum",)), 1.8)
        self.assertEqual(_metric_sum(metrics, ("vllm:time_to_first_token_seconds_count",)), 9.0)

    def test_targets_use_model_info_and_metrics_override(self) -> None:
        targets = _targets_from_rows(
            (
                {
                    "model_name": "qwen",
                    "litellm_params": {"model": "hosted_vllm/qwen", "api_base": "http://vllm:8000"},
                },
            )
        )
        self.assertEqual(len(targets), 1)
        self.assertEqual(targets[0].metrics_url, "http://vllm:8000/metrics")

    def test_default_metrics_url_removes_openai_v1_suffix(self) -> None:
        self.assertEqual(_default_metrics_url("http://vllm:8000/v1"), "http://vllm:8000/metrics")

    def test_explicit_targets_support_top_level_fields(self) -> None:
        targets = _targets_from_rows(
            (
                {
                    "id": "vllm-a",
                    "model_name": "qwen",
                    "api_base": "http://vllm-a:8000",
                    "metrics_url": "http://vllm-a:9000/metrics",
                },
            )
        )
        self.assertEqual(targets[0].target_id, "vllm-a")
        self.assertEqual(targets[0].metrics_url, "http://vllm-a:9000/metrics")


if __name__ == "__main__":
    unittest.main()
