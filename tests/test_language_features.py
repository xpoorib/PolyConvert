"""Targeted feature tests per adapter."""

from tests.conftest import assert_ok, assert_reparses, convert


def test_python_fstring_roundtrip():
    r = assert_ok(convert('name = "x"\nmsg = f"hi {name}!"\n',
                          "python", source="python"))
    assert_reparses(r, "python")
    assert "hi {name}" in r.output or "f\"hi" in r.output


def test_java_lambda_and_is_as():
    src = 'class T { void m() { var f = (x) -> x + 1; bool b = o is String; } }'
    r = assert_ok(convert(src, "java", source="java"))
    assert_reparses(r, "java")


def test_csharp_interpolation_and_properties():
    src = ('class T {\n'
           '  public string Name { get; set; }\n'
           '  void M() { Console.WriteLine($"hi {Name}!"); }\n'
           '}\n')
    r = assert_ok(convert(src, "csharp", source="csharp"))
    assert_reparses(r, "csharp")
    assert "$\"" in r.output


def test_php_colon_colon_and_instanceof():
    src = ('<?php\n'
           'class T { function m($x) { return $x instanceof Foo; } }\n')
    r = assert_ok(convert(src, "php", source="php"))
    assert_reparses(r, "php")


def test_sql_multiline_and_case():
    src = ("SELECT\n  name\nFROM users\nWHERE age > 21\n"
           "  AND status = 'active';\n"
           "SELECT CASE WHEN a THEN 1 ELSE 0 END FROM t;\n")
    r = assert_ok(convert(src, "sql", source="sql"))
    assert_reparses(r, "sql")


def test_sql_ddl_to_classes():
    src = "CREATE TABLE t (\n  id INTEGER,\n  name TEXT\n);\n"
    r = assert_ok(convert(src, "python", source="sql"))
    assert "class t" in r.output
    assert "id" in r.output and "name" in r.output


def test_json_data_roundtrip():
    src = '{"a": 1, "b": [1, 2, 3], "c": {"d": true}}\n'
    r = assert_ok(convert(src, "json", source="json"))
    assert_reparses(r, "json")


def test_html_css_passthrough():
    html = "<html><body><p>hi</p></body></html>\n"
    r = assert_ok(convert(html, "html", source="html"))
    assert "<p>hi</p>" in r.output
    css = "body { color: red; }\n"
    r = assert_ok(convert(css, "css", source="css"))
    assert "color" in r.output
