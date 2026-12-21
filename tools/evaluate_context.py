"""Оценка сборки контекста без API."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory

from app.context_builder import prepare_message


ROOT = Path(__file__).resolve().parents[1]
FILES = ("brand-profile.md", "content-strategy.md", "post-rules.md")


def cases():
    return json.loads((ROOT / "tests/test_cases.json").read_text(encoding="utf-8"))


def check(case):
    expected = case["expected"]
    documents = {name: (ROOT / name).read_text(encoding="utf-8") for name in FILES}
    with TemporaryDirectory() as directory:
        root = Path(directory)
        if case.get("missing"):
            del documents[case["file"]]
        elif "size" in case:
            documents[case["file"]] = case.get("character", "Я") * case["size"]
        for name, body in documents.items():
            (root / name).write_text(body, encoding="utf-8")
        try:
            result = prepare_message(case["text"], case.get("post"), root=root)
        except FileNotFoundError as exc:
            name = Path(exc.filename).name
            return f"missing {name}", expected == {"status": "missing", "file": name}

    if result is None:
        return "ignored", expected["status"] == "ignored"
    if expected["status"] != "ready":
        return "ready", False

    data = {
        "исходная_мысль": expected["note"],
        "предыдущий_вариант": expected["prior"],
        "пожелания_к_правке": expected["feedback"],
    }
    if "kept" in expected:
        documents[case["file"]] = "Я" * expected["kept"]
    sections = "\n\n".join(f"## {name}\n{documents[name]}" for name in FILES)
    rules, _, actual_sections = result["instructions"].partition("\n\n")
    checks = {
        "input": json.loads(result["input"]) == data,
        "documents": actual_sections == sections and all(d.strip() for d in documents.values()),
        "limit": f'не длиннее {expected["limit"]} символов.' in rules,
        "instructions": "задай вопросы в поле questions" in rules
                        and "не придумывай кейсы" in rules
                        and case["text"].strip() not in rules,
    }
    failed = [key for key, ok in checks.items() if not ok]
    if failed:
        return "mismatch " + ", ".join(failed), False
    return f'ready {expected["limit"]}', True


def main():
    dataset = cases()
    passed = 0
    for case in dataset:
        actual, success = check(case)
        passed += success
        print(f'| {case["id"]} | {case["name"]} | {case["expected"]["status"]} | {actual} | {"Да" if success else "Нет"} |')
    print(f"{passed}/{len(dataset)} = {passed / len(dataset):.2%}")


if __name__ == "__main__":
    main()
