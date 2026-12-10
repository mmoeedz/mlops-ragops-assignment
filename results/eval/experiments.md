| label | chunk_size | overlap | top_k | hybrid | faithfulness | answer_relevancy | context_precision | context_recall | answer_correctness | abstention_accuracy_unanswerable | abstention_accuracy_irrelevant | false_abstention_rate | latency_avg_s | latency_p95_s | avg_prompt_tokens | total_cost_usd | errors |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| c512_o10_k5_hybrid | 512 | 0.1 | 5 | True | 0.6912 | 0.6634 | 0.535 | 0.6464 | 0.5987 | 1.0 | 1.0 | 0.25 | 0.9168 | 2.275 | 2518.66 | 0.037395 | 0 |
| c256_o10_k5_hybrid | 256 | 0.1 | 5 | True | 0.5835 | 0.5941 | 0.5237 | 0.5663 | 0.5665 | 1.0 | 1.0 | 0.325 | 0.736 | 1.452 | 1401.68 | 0.021225 | 0 |
| c512_o10_k10_hybrid | 512 | 0.1 | 10 | True | 0.8293 | 0.7226 | 0.5504 | 0.8116 | 0.6336 | 1.0 | 1.0 | 0.15 | 1.0515 | 2.107 | 3102.54 | 0.046231 | 0 |
| c512_o10_k5_dense | 512 | 0.1 | 5 | False | 0.6851 | 0.6359 | 0.4864 | 0.6204 | 0.5408 | 1.0 | 1.0 | 0.275 | 0.8939 | 1.726 | 2500.58 | 0.037081 | 0 |
