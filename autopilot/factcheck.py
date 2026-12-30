#!/usr/bin/env python3
"""Keeps generated CVs and letters to the facts in config/candidate.md and config/cv.json.

A text fails when it names a technology from TECH that the facts never mention. In a CV that is
always a failure. In a letter it is allowed only inside an honest sentence ("no production AWS yet",
"learning GCP in a lab"), which is how the gap is meant to be stated.
"""
import re
import unicodedata

import settings

# Technologies a vacancy is likely to ask for. Only the ones absent from the facts matter.
# Another profession: add its terms to [factcheck] extra_terms in config/profile.toml.
TECH = """
AWS Amazon EC2 S3 EKS ECS Lambda CloudFormation CDK GCP GKE BigQuery Azure AKS Entra OpenStack OpenShift
Rancher Nomad Consul Vault Packer Pulumi Crossplane Terragrunt ArgoCD Argo Flux FluxCD Spinnaker Tekton
GitHub Actions CircleCI TeamCity Bamboo Octopus Azure DevOps Bitbucket Jira Kafka Pulsar NATS Redis
Memcached MongoDB Cassandra Elasticsearch OpenSearch MySQL MariaDB Oracle MSSQL Snowflake Databricks Spark
Hadoop Flink Datadog New Relic Splunk Dynatrace PagerDuty Opsgenie Sentry Jaeger Zipkin Thanos Mimir
VictoriaMetrics Istio Linkerd Envoy Cilium Calico Nginx HAProxy Traefik Kong Puppet Chef SaltStack
Golang Rust Java Kotlin Scala Node.js TypeScript JavaScript Ruby PHP C# .NET C++ PowerShell
VMware vSphere Hyper-V KVM Xen Ceph GlusterFS MinIO SonarQube Snyk Checkmarx Veracode Wiz Prisma
Kyverno OPA Gatekeeper Falco Keycloak Okta LDAP FreeIPA Windows Server Active Directory SAP Salesforce
ServiceNow CUDA Triton Kubeflow MLflow Ray Slurm PLC TIA Portal Siemens AutoCAD CATIA Inventor Revit
"""
MULTI = ["GitHub Actions", "Azure DevOps", "New Relic", "TIA Portal", "Windows Server", "Active Directory"]
HONEST = re.compile(r"\b(no|not|never|without|haven't|hasn't|don't|lab|labs|learning|studying|preparing|course)\b|"
                    r"\bне\b|\bнет\b|без |изуча|лаб|готовлю|учу|kurz|nemám|neman", re.I)


def _facts():
    text = settings.read("candidate.md") + "\n" + settings.read("cv.json")
    # Lines of candidate.md that say what the person has NOT done are not facts of experience.
    return "\n".join(line for line in text.splitlines() if not re.search(r"нет (продакшен-)?опыта|no experience", line, re.I))


def _terms():
    singles = [t for t in TECH.split() if t not in {"Actions", "DevOps", "Relic", "Portal", "Server", "Directory",
                                                       "New", "TIA", "Windows", "Active", "GitHub", "Amazon"}]
    return MULTI + singles + list(settings.section("factcheck").get("extra_terms") or [])


def _has(term, text, case=False):
    flags = re.I if not case else 0
    return re.search(rf"(?<![\w.#+-]){re.escape(term)}(?![\w#+])", text, flags) is not None


def unknown_terms(text, facts=None):
    """Technologies named in text that the facts never mention."""
    facts = facts if facts is not None else _facts()
    found = []
    for term in _terms():
        if _has(term, text, case=True) and not _has(term, facts):
            if term == "Azure" and _has("Azure DevOps", text) and not re.search(r"Azure(?! DevOps)", text):
                continue
            found.append(term)
    return found


def check_cv(texts):
    """texts: every string the tailored CV adds. Returns the list of violations."""
    facts = _facts()
    return sorted({t for s in texts for t in unknown_terms(s, facts)})


TECH_NAME = re.compile(r"\.(js|ts|jsx|tsx|json|ya?ml|toml)$|^asp\.net$")


HOST = r"(?:[\w-]+\.)+[^\W\d_]{2,}"


def own_links():
    """[(host, path)] of the candidate's own links: the only links a letter may contain."""
    p = settings.person()
    text = " ".join(str(p.get(k) or "") for k in ("signature", "website", "linkedin", "github")).lower()
    return [(host.removeprefix("www."), path.rstrip("/.,;:)"))
            for host, path in re.findall(rf"(?<![\w@.-])({HOST})(/[^\s?#]*)?", text)]


def _is_own(host, path):
    """github.com/me is ours, github.com/someone is not; a site given without a path is ours as a whole."""
    if ".." in path or "%" in path or "\\" in path:
        return False
    path = re.split(r"[?#]", path)[0]
    return any(host.removeprefix("www.") == h and (not path.strip("/") or path == p or path.startswith(p + "/"))
               for h, p in own_links())


def foreign_links(text):
    """Links and e-mail addresses that are not the candidate's own: vacancy text could have planted them.

    Any dotted word that could be a host counts, with or without a scheme, path or port. Exceptions: the
    candidate's own links and e-mail, names from the candidate's facts, and file-like names such as Node.js.
    """
    text = unicodedata.normalize("NFKC", text or "").replace("\u3002", ".")
    text = "".join(c for c in text if unicodedata.category(c) != "Cf")  # zero-width characters
    email = str(settings.person().get("email") or "").lower()
    named = set(re.findall(HOST, _facts().lower()))
    bad = set()
    tokens = []
    for word in re.split(r'[\s<>"]+', text):  # a link is taken whole, as a mail client or a browser would
        tokens += [word] if "/" in word or "\\" in word else re.split(r"[()\[\]'«»,;]+", word)
    for token in tokens:
        token = token.strip(".,;:!?*`'«»()[]").lower()
        if not token or token == email:
            continue
        if re.search(rf"[^/\s]@{HOST}", token):
            bad.add(token)
            continue
        for match in re.finditer(rf"{HOST}|(?<=//)[^/?#]+", token):
            host, path = match.group(0), token[match.end():]
            plain = host == token
            if _is_own(host, path) or (plain and (TECH_NAME.search(host) or host in named)):
                continue
            bad.add(host)
    return sorted(bad)


def check_letter(letter):
    """A letter may name a missing technology only in a sentence that states the gap."""
    facts, bad = _facts(), set()
    for sentence in re.split(r"(?<=[.!?\n])\s+", letter):
        terms = unknown_terms(sentence, facts)
        if terms and not HONEST.search(sentence):
            bad.update(terms)
    style = []
    if re.search(r"[—–]", letter):
        style.append("тире")
    if re.search(r"\b(passionate|thrilled|excited|eager|delve|leverage|robust|seamless|spearheaded|cutting-edge)\b",
                 letter, re.I):
        style.append("штамп")
    foreign = foreign_links(letter)
    if foreign:
        style.append("чужие ссылки: " + ", ".join(foreign[:3]))
    return sorted(bad), style


if __name__ == "__main__":
    import sys
    text = sys.stdin.read()
    print({"cv": check_cv([text]), "letter": check_letter(text)})
