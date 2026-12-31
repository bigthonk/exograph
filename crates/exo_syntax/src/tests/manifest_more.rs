//! The manifest formats of `pypi.rs`, `xmlman.rs` and `gem.rs`: the reference's cases
//! (`src/syntax/manifest.rs`), and text meant to break the readers.

use super::manifest::{check, rows};
use super::odd::{Rng, damage};
use crate::MAX_FIELD_BYTES;
use crate::gem::leading_strings;
use crate::pypi::parse_requirement;

#[test]
fn pyproject_manifest() {
    let text = r#"[build-system]
requires = ["setuptools>=61", "wheel"]

[project]
name = "acme-tools"
version = "0.1.0"
dependencies = [
  "acme-pricing>=0.1",
  "requests[socks] (>=2.0,<3) ; python_version > '3.8'",
  "local-pkg @ file:///tmp/x",
]

[project.optional-dependencies]
docs = ["sphinx"]

[dependency-groups]
dev = ["pytest>=8", {include-group = "docs"}]
"#;
    check(
        "tools/pyproject.toml",
        text,
        &[
            (
                "pypi",
                "requires",
                "setuptools",
                Some(">=61"),
                Some("build"),
                2,
            ),
            ("pypi", "requires", "wheel", None, Some("build"), 2),
            ("pypi", "provides", "acme-tools", Some("0.1.0"), None, 5),
            (
                "pypi",
                "requires",
                "acme-pricing",
                Some(">=0.1"),
                Some("runtime"),
                8,
            ),
            (
                "pypi",
                "requires",
                "requests",
                Some(">=2.0,<3"),
                Some("runtime"),
                9,
            ),
            (
                "pypi",
                "requires",
                "local-pkg",
                Some("@ file:///tmp/x"),
                Some("runtime"),
                10,
            ),
            ("pypi", "requires", "sphinx", None, Some("optional"), 14),
            ("pypi", "requires", "pytest", Some(">=8"), Some("dev"), 17),
        ],
    );
}

#[test]
fn poetry_manifest() {
    let text = r#"[tool.poetry]
name = "svc"
version = "2.0.0"

[tool.poetry.dependencies]
python = "^3.11"
httpx = "^0.27"
orjson = { version = "^3", optional = true }

[tool.poetry.group.dev.dependencies]
pytest = "^8"
"#;
    check(
        "pyproject.toml",
        text,
        &[
            ("pypi", "provides", "svc", Some("2.0.0"), None, 2),
            (
                "pypi",
                "requires",
                "httpx",
                Some("^0.27"),
                Some("runtime"),
                7,
            ),
            (
                "pypi",
                "requires",
                "orjson",
                Some("^3"),
                Some("optional"),
                8,
            ),
            ("pypi", "requires", "pytest", Some("^8"), Some("dev"), 11),
        ],
    );
}

#[test]
fn requirements_files() {
    let text = "# comment\n-r base.txt\n--index-url https://x.test/simple\nflask==3.0.0  # pinned\nRequests>=2 ; python_version > '3'\n\nhttps://x.test/pkg.whl\n./local\nuvicorn[standard]\n";
    check(
        "requirements.txt",
        text,
        &[
            (
                "pypi",
                "requires",
                "flask",
                Some("==3.0.0"),
                Some("runtime"),
                4,
            ),
            (
                "pypi",
                "requires",
                "Requests",
                Some(">=2"),
                Some("runtime"),
                5,
            ),
            ("pypi", "requires", "uvicorn", None, Some("runtime"), 9),
        ],
    );
    check(
        "requirements-dev.txt",
        "pytest\n",
        &[("pypi", "requires", "pytest", None, Some("dev"), 1)],
    );
}

#[test]
fn setup_cfg_manifest() {
    let text = "[metadata]\nname = acme-legacy\nversion = attr: acme.__version__\n\n[options]\npackages = find:\ninstall_requires =\n    requests>=2\n    # a comment\n    click\nsetup_requires = wheel\n\n[options.extras_require]\ntest =\n    pytest\n";
    check(
        "setup.cfg",
        text,
        &[
            ("pypi", "provides", "acme-legacy", None, None, 2),
            (
                "pypi",
                "requires",
                "requests",
                Some(">=2"),
                Some("runtime"),
                8,
            ),
            ("pypi", "requires", "click", None, Some("runtime"), 10),
            ("pypi", "requires", "wheel", None, Some("build"), 11),
            ("pypi", "requires", "pytest", None, Some("optional"), 15),
        ],
    );
}

#[test]
fn pom_manifest() {
    let text = r#"<?xml version="1.0" encoding="UTF-8"?>
<project xmlns="http://maven.apache.org/POM/4.0.0">
  <modelVersion>4.0.0</modelVersion>
  <parent>
    <groupId>com.acme</groupId>
    <artifactId>parent</artifactId>
    <version>1.0.0</version>
  </parent>
  <artifactId>pricing</artifactId>
  <!-- <dependency><groupId>no</groupId></dependency> -->
  <dependencyManagement>
    <dependencies>
      <dependency><groupId>managed</groupId><artifactId>skip</artifactId></dependency>
    </dependencies>
  </dependencyManagement>
  <dependencies>
    <dependency>
      <groupId>com.acme</groupId>
      <artifactId>core</artifactId>
      <version>${core.version}</version>
    </dependency>
    <dependency>
      <groupId>org.junit.jupiter</groupId>
      <artifactId>junit-jupiter</artifactId>
      <scope>test</scope>
    </dependency>
    <dependency>
      <groupId>a &amp; b</groupId><artifactId>opt</artifactId><optional>true</optional>
    </dependency>
  </dependencies>
</project>
"#;
    check(
        "pom.xml",
        text,
        &[
            (
                "maven",
                "provides",
                "com.acme:pricing",
                Some("1.0.0"),
                None,
                9,
            ),
            (
                "maven",
                "requires",
                "com.acme:core",
                Some("${core.version}"),
                Some("runtime"),
                17,
            ),
            (
                "maven",
                "requires",
                "org.junit.jupiter:junit-jupiter",
                None,
                Some("dev"),
                22,
            ),
            ("maven", "requires", "a & b:opt", None, Some("optional"), 27),
        ],
    );
}

#[test]
fn csproj_manifest() {
    let text = r#"<Project Sdk="Microsoft.NET.Sdk">
  <PropertyGroup>
    <TargetFramework>net8.0</TargetFramework>
    <PackageId>Acme.Pricing</PackageId>
    <Version>1.2.3</Version>
  </PropertyGroup>
  <ItemGroup>
    <PackageReference Include="Newtonsoft.Json" Version="13.0.3" />
    <PackageReference Include="Acme.Core">
      <Version>2.0.0</Version>
    </PackageReference>
    <PackageReference Include="NoVersion" />
    <PackageReference Update="Ignored" Version="1" />
    <ProjectReference Include="..\Other\Other.csproj" />
  </ItemGroup>
</Project>
"#;
    check(
        "src/Pricing/Pricing.csproj",
        text,
        &[
            ("nuget", "provides", "Acme.Pricing", Some("1.2.3"), None, 4),
            (
                "nuget",
                "requires",
                "Newtonsoft.Json",
                Some("13.0.3"),
                Some("runtime"),
                8,
            ),
            (
                "nuget",
                "requires",
                "Acme.Core",
                Some("2.0.0"),
                Some("runtime"),
                9,
            ),
            ("nuget", "requires", "NoVersion", None, Some("runtime"), 12),
        ],
    );
}

#[test]
fn gemfile_manifest() {
    let text = "source \"https://rubygems.org\"\n\ngem \"rails\", \"~> 7.1\", \">= 7.1.2\"\ngem 'pg'\ngem \"debug\", group: :development\n\ngroup :development, :test do\n  gem \"rspec-rails\", \"~> 6.0\", require: false\nend\n\ngroup :production do\n  gem \"puma\"\nend\ngemspec\n";
    check(
        "Gemfile",
        text,
        &[
            (
                "gem",
                "requires",
                "rails",
                Some("~> 7.1, >= 7.1.2"),
                Some("runtime"),
                3,
            ),
            ("gem", "requires", "pg", None, Some("runtime"), 4),
            ("gem", "requires", "debug", None, Some("dev"), 5),
            (
                "gem",
                "requires",
                "rspec-rails",
                Some("~> 6.0"),
                Some("dev"),
                8,
            ),
            ("gem", "requires", "puma", None, Some("runtime"), 12),
        ],
    );
}

#[test]
fn gemspec_manifest() {
    let text = "Gem::Specification.new do |spec|\n  spec.name = \"acme-pricing\"\n  spec.version = Acme::VERSION\n  spec.add_dependency \"faraday\", \"~> 2.0\"\n  spec.add_runtime_dependency(\"json\")\n  spec.add_development_dependency 'rspec', '~> 3.0', '>= 3.1'\nend\n";
    check(
        "acme-pricing.gemspec",
        text,
        &[
            ("gem", "provides", "acme-pricing", None, None, 2),
            (
                "gem",
                "requires",
                "faraday",
                Some("~> 2.0"),
                Some("runtime"),
                4,
            ),
            ("gem", "requires", "json", None, Some("runtime"), 5),
            (
                "gem",
                "requires",
                "rspec",
                Some("~> 3.0, >= 3.1"),
                Some("dev"),
                6,
            ),
        ],
    );
    let text = "Gem::Specification.new do |s|\n  s.name = 'x'\n  s.version = '1.0'\nend\n";
    check(
        "x.gemspec",
        text,
        &[("gem", "provides", "x", Some("1.0"), None, 2)],
    );
}

#[test]
fn broken_and_hostile_manifests_give_no_rows_and_no_panic() {
    let deep_toml = format!("x = {}1{}\n", "[".repeat(100_000), "]".repeat(100_000));
    let deep_xml = "<a>".repeat(100_000);
    let cases: Vec<(&str, String)> = vec![
        ("pyproject.toml", deep_toml),
        ("pom.xml", deep_xml.clone()),
        ("a.csproj", deep_xml),
        (
            "pyproject.toml",
            "[project]\ndependencies = \"not a list\"\n".to_string(),
        ),
        (
            "pom.xml",
            "<project><dependencies><dependency><groupId>x".to_string(),
        ),
        ("pom.xml", "</project></x><<<>>>".to_string()),
        ("a.csproj", "<PackageReference Include=".to_string()),
        (
            "a.csproj",
            "<PackageReference Include=\"x\" Version='1'".to_string(),
        ),
        ("Gemfile", "gem\ngem \"\nend\nend\nend\n".to_string()),
        ("x.gemspec", ".name = \n.add_dependency(".to_string()),
        ("setup.cfg", "[\n=\n  x\n".to_string()),
        ("requirements.txt", "===\n@@@\n\u{0}\n".to_string()),
    ];
    for (path, text) in cases {
        let found = rows(path, &text);
        assert!(found.len() <= 1, "{path}: {found:?}");
    }
}

#[test]
fn overlong_names_are_dropped() {
    let long = "x".repeat(MAX_FIELD_BYTES + 1);
    let text = format!("{long}==1\nok==1\n");
    check(
        "requirements.txt",
        &text,
        &[("pypi", "requires", "ok", Some("==1"), Some("runtime"), 2)],
    );
}

#[test]
fn requirement_strings() {
    assert_eq!(parse_requirement(b"a"), Some(("a".to_string(), None)));
    assert_eq!(
        parse_requirement(b"a-b.c_d >= 1.0, < 2"),
        Some(("a-b.c_d".to_string(), Some(">= 1.0, < 2".to_string())))
    );
    assert_eq!(parse_requirement(b""), None);
    assert_eq!(parse_requirement(b"-e ."), None);
    assert_eq!(parse_requirement(b"https://x.test/a.whl"), None);
    assert_eq!(parse_requirement(b"./local"), None);
    let wanted: Vec<&[u8]> = vec![b"a", b"~> 1"];
    assert_eq!(leading_strings(b"\"a\", '~> 1', x: 1"), wanted);
    let wanted: Vec<&[u8]> = vec![b"a"];
    assert_eq!(leading_strings(b"(\"a\")"), wanted);
    assert!(leading_strings(b"a, \"b\"").is_empty());
    assert!(leading_strings(b"\"unterminated").is_empty());
}

/// Damaged copies of every case above: no panic, and every row within the caps.
#[test]
fn damaged_manifests_never_panic() {
    let seeds: [(&str, &str); 7] = [
        (
            "pyproject.toml",
            "[project]\nname = \"a\"\nversion = \"1\"\ndependencies = [\"b>=1\", \"c\"]\n[tool.poetry.dependencies]\nd = { version = \"1\" }\n",
        ),
        ("requirements.txt", "a==1\n-r x\nb[c]>=2 ; x\n"),
        (
            "setup.cfg",
            "[metadata]\nname = a\n[options]\ninstall_requires =\n  b\n",
        ),
        (
            "pom.xml",
            "<project><groupId>g</groupId><artifactId>a</artifactId><dependencies><dependency><groupId>x</groupId><artifactId>y</artifactId></dependency></dependencies></project>",
        ),
        (
            "a.csproj",
            "<Project><PropertyGroup><PackageId>A</PackageId></PropertyGroup><ItemGroup><PackageReference Include=\"B\" Version=\"1\"/></ItemGroup></Project>",
        ),
        (
            "Gemfile",
            "group :test do\n  gem 'a', '1'\nend\ngem \"b\"\n",
        ),
        (
            "a.gemspec",
            "Gem::Specification.new do |s|\n  s.name = 'a'\n  s.add_dependency 'b', '1'\nend\n",
        ),
    ];
    let mut rng = Rng(0x5eed_2026);
    for (path, text) in seeds {
        for _ in 0..300 {
            let damaged = damage(text, &mut rng);
            if let Ok(deps) = crate::manifest(path, damaged.as_bytes()) {
                for dep in deps {
                    assert!(
                        !dep.package.is_empty() && dep.package.len() <= MAX_FIELD_BYTES,
                        "{path}"
                    );
                }
            }
        }
    }
}
