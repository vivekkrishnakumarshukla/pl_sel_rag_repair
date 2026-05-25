from __future__ import annotations

import re
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Iterable

from ..pipeline.module_utils import infer_module_from_relpath


@dataclass
class JavaChunk:
    id: str
    kind: str
    file: str
    className: str | None
    methodName: str | None
    annotations: list[str]
    summary: str
    text: str
    metadata: dict

    def to_dict(self) -> dict:
        return asdict(self)


JAVA_EXTENSIONS = {".java"}


def scan_java_project(root: str | Path) -> list[dict]:
    root = Path(root)
    chunks: list[dict] = []
    for java_file in sorted(root.rglob("*.java")):
        chunks_for_file = scan_java_file(java_file, root)
        chunks.extend(c.to_dict() for c in chunks_for_file)
    return chunks


def scan_java_file(path: Path, project_root: Path) -> list[JavaChunk]:
    text = path.read_text(encoding="utf-8", errors="ignore")
    rel = str(path.relative_to(project_root)).replace("\\", "/")
    class_name = find_class_name(text) or path.stem
    kind = classify_java_file(path, text)
    locators = extract_findby_locators(text)
    integrations = detect_integrations(text)
    methods = [m for m in extract_methods(text) if m.get("name") != class_name]
    module = infer_module_from_relpath(rel, class_name, kind)

    chunks: list[JavaChunk] = []
    file_summary = summarize_file(kind, class_name, methods, locators)
    chunks.append(JavaChunk(
        id=f"file::{rel}",
        kind=kind,
        file=rel,
        className=class_name,
        methodName=None,
        annotations=[],
        summary=file_summary,
        text=trim_text(text, 20000),
        metadata={"locators": locators, "methodCount": len(methods), "projectArea": infer_project_area(path), "module": module, "integrations": integrations},
    ))

    for m in methods:
        m_kind = classify_method(kind, m["annotations"], m["name"], m.get("signature", ""))
        summary = summarize_method(class_name, m, locators)
        chunks.append(JavaChunk(
            id=f"method::{rel}::{m['name']}",
            kind=m_kind,
            file=rel,
            className=class_name,
            methodName=m["name"],
            annotations=m["annotations"],
            summary=summary,
            text=trim_text(m["text"], 12000),
            metadata={"signature": m["signature"], "locators": locators, "calls": extract_method_calls(m["text"]), "locatorsUsed": extract_locator_hits(m["text"], locators), "module": module, "integrations": detect_integrations(m["text"])},
        ))
    return chunks



def detect_integrations(text: str) -> dict[str, object]:
    """Best-effort detection of JDBC/API integration evidence in Java source.

    This does not migrate Java implementation details. It preserves enough
    evidence so the NL and Playwright generation steps can expose clean DB/API
    capabilities in the resulting framework.
    """
    lower = text.lower()
    jdbc = any(token in lower for token in [
        'jdbc:', 'drivermanager.getconnection', 'java.sql.', 'javax.sql.', 'preparedstatement', 'resultset', 'connection ', 'connection\n'
    ])
    api = any(token in lower for token in [
        'restassured', 'given().', 'when().', 'then().', 'okhttpclient', 'httpclient', 'httprequest',
        'resttemplate', 'webclient', 'urlconnection', 'httpurlconnection', '.get(', '.post(', '.put(', '.delete('
    ]) and any(token in lower for token in ['http://', 'https://', '/api/', 'endpoint', 'request', 'response'])
    jdbc_urls = sorted(set(re.findall(r'jdbc:[^"\'\s)]+', text)))[:20]
    http_urls = sorted(set(re.findall(r'https?://[^"\'\s)]+', text)))[:50]
    api_paths = sorted(set(re.findall(r'["\'](/(?:api|rest|service|v\d+)/[^"\']*)["\']', text)))[:50]
    libraries: list[str] = []
    library_patterns = {
        'jdbc': r'jdbc:|DriverManager|getConnection|PreparedStatement|ResultSet',
        'rest-assured': r'RestAssured|given\s*\(\s*\)',
        'okhttp': r'OkHttpClient|okhttp3',
        'java-http-client': r'java\.net\.http|HttpClient|HttpRequest',
        'spring-rest-template': r'RestTemplate',
        'spring-web-client': r'WebClient',
    }
    for name, pattern in library_patterns.items():
        if re.search(pattern, text, flags=re.I):
            libraries.append(name)
    return {
        'hasJdbc': jdbc,
        'hasApiCalls': api,
        'jdbcUrls': jdbc_urls,
        'httpUrls': http_urls,
        'apiPaths': api_paths,
        'libraries': libraries,
    }


def find_class_name(text: str) -> str | None:
    m = re.search(r"\b(?:public\s+)?(?:abstract\s+|final\s+)?class\s+(\w+)", text)
    return m.group(1) if m else None


def classify_java_file(path: Path, text: str) -> str:
    """Classify files from real-world Selenium/TestNG layouts.

    Large frameworks often do not follow Maven's `src/test/java/.../tests` layout.
    Common layouts are supported, including:
    - src/pages, src/pageObjects, src/screens, src/ui/pages
    - core/ui_base/base page classes
    - top-level tests folder adjacent to src
    - modules where Test classes are outside src/test/java
    """
    normalized = str(path).replace("\\", "/")
    lower = normalized.lower()
    path_parts = {part.lower() for part in Path(normalized).parts}
    file_name = path.name.lower()
    class_name = (find_class_name(text) or path.stem).lower()
    text_lower = text.lower()

    has_test_annotation = bool(re.search(r"@(?:org\.testng\.annotations\.)?test\b", text_lower))
    looks_like_test_dir = bool(path_parts & {"test", "tests", "e2e", "uitests", "regression", "smoke"})
    looks_like_test_name = file_name.endswith(("test.java", "tests.java", "it.java", "e2e.java")) or class_name.endswith(("test", "tests", "it", "e2e"))
    if has_test_annotation or "org.testng" in text_lower or looks_like_test_dir or looks_like_test_name:
        # Any Java file directly under or below tests/ is treated as a test container.
        # Non-@Test helper methods are filtered later by classify_method().
        return "test_file"

    has_page_api = any(token in text_lower for token in ["@findby", "pagefactory", "webelement", "by.", "org.openqa.selenium"] )
    looks_like_page_dir = bool(path_parts & {"page", "pages", "pageobject", "pageobjects", "screen", "screens", "ui", "ui_base", "basepage"})
    looks_like_page_name = class_name.endswith(("page", "screen", "view")) or file_name.endswith(("page.java", "screen.java", "view.java"))
    if has_page_api or looks_like_page_name or (looks_like_page_dir and not looks_like_test_dir):
        return "page_file"

    return "support_file"


def classify_method(file_kind: str, annotations: list[str], name: str, signature: str = "") -> str:
    ann = "\n".join(annotations).lower()
    if re.search(r"@(?:[\w.]+\.)?test\b", ann):
        return "test_method"
    if re.search(r"@(?:[\w.]+\.)?dataprovider\b", ann):
        return "data_provider_method"
    if any(a in ann for a in ["@before", "@after"]):
        return "test_lifecycle_method"
    if file_kind == "page_file":
        return "page_method"
    # Enterprise suites often keep executable tests directly under tests/*.java
    # and sometimes omit @Test in wrapper scripts. Treat likely business methods
    # in test_file classes as tests, while excluding lifecycle/helper methods.
    if file_kind == "test_file":
        lower_name = (name or "").lower()
        # Exclude lifecycle/helper/data-provider style methods first.
        if re.match(r"^(setup|set_up|before|after|tear|teardown|init|cleanup|data|provider|helper|util|get|set|is|wait|build|create_driver|driver)", lower_name):
            return "support_method"
        if re.match(r"^(test|verify|validate|should|user|admin|customer|create|update|delete|search|login|logout|open|submit|place|add|remove|view|edit|root)", name or "", flags=re.I):
            return "test_method"
        # Real enterprise test files under tests/*.java often use package-private
        # methods or business names that do not start with test*.  When the file
        # has already been classified as a test container, treat any non-private,
        # non-static executable void method as a source test unless excluded above.
        if not re.search(r"\b(static|private)\b", signature) and re.search(r"\bvoid\s+" + re.escape(name or "") + r"\s*\(", signature):
            return "test_method"
        if re.search(r"\b(public|protected)\b", signature) and not re.search(r"\b(static|private)\b", signature):
            return "test_method"
    return "support_method"


def infer_project_area(path: Path) -> str:
    parts = [part.lower() for part in path.parts]
    if any(part in {"test", "tests", "e2e", "regression", "smoke"} for part in parts):
        return "tests"
    if any(part in {"page", "pages", "pageobject", "pageobjects", "screen", "screens"} for part in parts):
        return "pages"
    if any(part in {"core", "base", "ui_base", "framework", "common", "utils", "utilities"} for part in parts):
        return "support"
    return "source"


def extract_findby_locators(text: str) -> list[dict[str, str]]:
    pattern = re.compile(
        r"@FindBy\s*\((?P<args>.*?)\)\s*(?:private|public|protected)?\s*(?:WebElement|List\s*<\s*WebElement\s*>)\s+(?P<name>\w+)",
        flags=re.S,
    )
    locators: list[dict[str, str]] = []
    for m in pattern.finditer(text):
        args = " ".join(m.group("args").split())
        how = "unknown"
        value = args
        kv = re.search(r"(id|name|xpath|css|cssSelector|className|linkText|partialLinkText|tagName)\s*=\s*\"([^\"]+)\"", args)
        if kv:
            how = kv.group(1)
            value = kv.group(2)
        locators.append({"name": m.group("name"), "how": how, "value": value, "raw": args})
    return locators


def extract_methods(text: str) -> list[dict]:
    # Matches common Java method signatures and uses brace matching for body.
    signature_re = re.compile(
        r"(?P<annotations>(?:\s*@[\w.]+(?:\([^)]*\))?\s*)*)"
        # Access modifier is optional because many enterprise Selenium page
        # objects use package-private helper/page methods.
        r"(?P<signature>(?:(?:public|private|protected)\s+)?(?:static\s+)?(?:final\s+)?(?:synchronized\s+)?(?:<[^>{}]+>\s*)?[\w<>\[\], ?]+\s+(?P<name>\w+)\s*\([^;{}]*\)\s*(?:throws\s+[\w, ]+\s*)?)\{",
        flags=re.S,
    )
    methods: list[dict] = []
    for m in signature_re.finditer(text):
        start_brace = m.end() - 1
        end = find_matching_brace(text, start_brace)
        if end == -1:
            continue
        annotations = [a.strip() for a in re.findall(r"@[\w.]+(?:\([^)]*\))?", m.group("annotations") or "", flags=re.S)]
        method_text = text[m.start():end + 1]
        methods.append({
            "name": m.group("name"),
            "signature": " ".join(m.group("signature").split()),
            "annotations": annotations,
            "text": method_text,
        })
    return methods


def find_matching_brace(text: str, open_index: int) -> int:
    depth = 0
    in_str = False
    escape = False
    for i in range(open_index, len(text)):
        ch = text[i]
        if in_str:
            if escape:
                escape = False
            elif ch == "\\":
                escape = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return i
    return -1



def extract_method_calls(method_text: str) -> list[str]:
    ignored = {
        "if", "for", "while", "switch", "catch", "return", "new", "assert",
        "String", "Integer", "Boolean", "List", "Map", "System", "Arrays"
    }
    calls = []
    for name in re.findall(r"\b([A-Za-z_$][\w$]*)\s*\(", method_text):
        if name not in ignored and name not in calls:
            calls.append(name)
    return calls[:80]


def extract_locator_hits(method_text: str, locators: list[dict[str, str]]) -> list[str]:
    hits = []
    for locator in locators:
        name = locator.get("name", "")
        if name and re.search(rf"\b{re.escape(name)}\b", method_text) and name not in hits:
            hits.append(name)
    return hits

def summarize_file(kind: str, class_name: str, methods: list[dict], locators: list[dict]) -> str:
    method_names = ", ".join(m["name"] for m in methods[:20])
    locator_names = ", ".join(l["name"] for l in locators[:20])
    return f"{kind} class {class_name}. Methods: {method_names}. Locators: {locator_names}."


def summarize_method(class_name: str, m: dict, locators: list[dict]) -> str:
    calls = sorted(set(re.findall(r"\b(\w+)\s*\(", m["text"])))[:30]
    locator_hits = [l["name"] for l in locators if l["name"] in m["text"]]
    return f"Method {class_name}.{m['name']} annotations={m['annotations']} calls={calls} locators={locator_hits}"


def trim_text(text: str, max_chars: int) -> str:
    text = text.strip()
    return text if len(text) <= max_chars else text[:max_chars] + "\n/* ...trimmed... */"
