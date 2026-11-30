"""Export agreed development examples; no training or test assignment."""
import argparse
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

from check_development_gold import check

REVIEWS = (
    "DEVELOPMENT_GOLD_REVIEW_2026-11-29.json",
    "DEVELOPMENT_GOLD_C04_REVIEW_2026-11-29.json",
    "DEVELOPMENT_GOLD_C05_REVIEW_2026-12-01.json",
)


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def local(repo, name):
    path = repo / name
    if path.is_symlink() or not path.resolve().is_relative_to(repo):
        raise ValueError("Путь вне репозитория")
    return path


def unique(rows, key):
    result = {row[key]: row for row in rows}
    if len(result) != len(rows):
        raise ValueError("Повторяющиеся идентификаторы")
    return result


def export(repo, output, review_names=REVIEWS):
    repo, output = Path(repo).resolve(), Path(output)
    if output.exists():
        raise FileExistsError("Каталог экспорта уже существует")
    registry_raw = (repo / "SCENARIO_REGISTRY.json").read_bytes()
    registry = unique(json.loads(registry_raw)["cases"], "case_id")
    pairs, provenance, seen, prompts = [], [], set(), set()
    for review_name in review_names:
        review_raw = local(repo, review_name).read_bytes()
        review = json.loads(review_raw)
        if review["decision"] != "conclusions_agreed":
            raise ValueError("Согласие с выводами отсутствует")
        draft_path = local(repo, review["draft_file"])
        draft_raw = draft_path.read_bytes()
        if sha(draft_raw) != review["draft_sha256"]:
            raise ValueError("Черновик изменён после согласования")
        examples = unique(json.loads(draft_raw)["examples"], "case_id")
        approvals = unique(review["examples"], "case_id")
        if examples.keys() != approvals.keys():
            raise ValueError("Состав согласования не совпадает с черновиком")
        checked = check(repo, draft_path)
        if checked["draft_sha256"] != sha(draft_raw):
            raise ValueError("Черновик изменён во время проверки")
        verified = unique(checked["examples"], "case_id")
        for case_id, example in examples.items():
            approval, case, evidence = approvals[case_id], registry[case_id], verified[case_id]
            if case_id in seen:
                raise ValueError("Повторный случай")
            seen.add(case_id)
            if (case["partition"] != "development" or case["held_out_eligible"] is not False
                    or case["gold_review_file"] != review_name):
                raise ValueError("Несовместимое назначение случая в реестре")
            if not (example["incident_id"] == approval["incident_id"] == case["incident_id"] == evidence["incident_id"]):
                raise ValueError("Идентификаторы инцидента не совпадают")
            answer = example["answer"]
            if (approval["decision"] != "conclusions_agreed" or not answer.strip()
                    or sha(answer.encode("utf-8")) != approval["answer_sha256"]):
                raise ValueError("Ответ не соответствует согласованию")
            prompt_raw = local(repo, example["prompt_file"]).read_bytes()
            digest = sha(prompt_raw)
            if digest != evidence["prompt_sha256"] or (
                    example.get("prompt_sha256") and example["prompt_sha256"] != digest):
                raise ValueError("Хеш запроса не совпадает")
            if digest in prompts:
                raise ValueError("Повторный запрос в наборе")
            prompts.add(digest)
            # Only these two fields become model messages, never operator/review fields.
            pairs.append({"messages": [
                {"role": "user", "content": prompt_raw.decode("utf-8")},
                {"role": "assistant", "content": answer},
            ]})
            provenance.append({
                "line": len(pairs), "case_id": case_id, "incident_id": example["incident_id"],
                "partition": "development", "held_out_eligible": False,
                "family": case["family"], "origin_group": "development_" + case_id,
                "origin_group_scope": "Все повторы и производные случая; исторические связи требуют отдельного аудита.",
                "prompt_sha256": digest, "answer_sha256": approval["answer_sha256"],
                "draft_file": review["draft_file"], "draft_sha256": sha(draft_raw),
                "review_file": review_name, "review_sha256": sha(review_raw),
                "review_scope": review["review_scope"],
                "independent_expert_review": review["independent_expert_review"],
                "evidence_check": evidence,
            })
    if not pairs:
        raise ValueError("Нет примеров для экспорта")
    data = ("\n".join(json.dumps(p, ensure_ascii=False) for p in pairs) + "\n").encode("utf-8")
    manifest = {
        "schema": 1, "created_at": datetime.now(timezone.utc).isoformat(),
        "status": "development_export_not_training_assignment",
        "examples_count": len(pairs), "data_sha256": sha(data),
        "registry_sha256": sha(registry_raw), "examples": provenance,
        "limitations": ["Согласие с выводами не является независимой экспертной оценкой.",
                       "Экспорт не запускает обучение и не создаёт независимый тест.",
                       "Проверка источников не проверяет смысл каждого утверждения."],
    }
    # Validate the whole batch before creating the destination. Existing runs are immutable.
    output.mkdir(parents=True, exist_ok=False)
    (output / "examples.jsonl").write_bytes(data)
    (output / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    (output / "COMPLETE").write_text(sha(data) + "\n", encoding="ascii")
    return manifest


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    try:
        result = export(Path(__file__).resolve().parents[1], args.output_dir)
    except (ValueError, KeyError, OSError) as exc:
        parser.exit(1, f"Экспорт остановлен: {exc}\n")
    print("Проверено и экспортировано примеров:", result["examples_count"])
    print("Сохранено:", args.output_dir)
    print("Назначение: разработка. Обучение не запускалось.")
