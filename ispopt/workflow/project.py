"""Validate the owner-authored project and freeze its evaluator dependencies."""

from copy import deepcopy
from hashlib import sha256
import importlib
from pathlib import Path
import re
import sys
from types import ModuleType

from ispopt.explore.decode import parse
from ispopt.explore.engine import MAX_BATCH, MAX_ROUNDS, fingerprint

ROOT = Path(__file__).resolve().parents[2]
ASSETS = frozenset(
    {"original", "iq", "train", "development", "holdout", "quality", "area_tool"}
)
STRATEGIES = {
    "direct": None,
    "released": "ispopt.explore.planner",
    "research": "ispopt.workflow.research",
    "planner-b": "benchmark.explore_ab.planner_b",
    "planner-c": "benchmark.explore_ab.planner_c",
}
STRATEGY_SOURCES = (
    "guidance.py",
    "learning.py",
    "semantics.py",
    "hypothesis.py",
    "assurance.py",
    "model_context.py",
    "runtime.py",
)


def protocol_hash(config, sources):
    """The same exact identity protects experiment creation, resume and qualification."""
    return fingerprint({"config": config, "sources": sources})


def strategy_implementation_hash(config, sources):
    return fingerprint(
        [
            config["strategy"],
            {
                key: value
                for key, value in sources.items()
                if key.startswith("planner:")
            },
            *(sources[key] for key in STRATEGY_SOURCES),
        ]
    )


def lead_strategy_hash(implementation, research_card):
    """Bind search policy to portable role identities, leaving the brief per project."""
    return fingerprint(
        [
            implementation,
            {
                "version": research_card["version"],
                "maxActionsPerRound": research_card["maxActionsPerRound"],
                "developmentProbes": research_card.get("developmentProbes", False),
                **(
                    {"developmentInterventions": True}
                    if research_card.get("developmentInterventions")
                    else {}
                ),
                "policy": research_card.get("policy", "adaptive"),
                "libraryHash": research_card.get("libraryHash"),
                **(
                    {"depth": research_card["depth"]}
                    if "depth" in research_card
                    else {}
                ),
                **(
                    {"libraryLineage": research_card["libraryLineage"]}
                    if "libraryLineage" in research_card
                    else {}
                ),
                "providers": {
                    role: {
                        "kind": identity["kind"],
                        "strategyFingerprint": identity.get("strategyFingerprint"),
                    }
                    for role, identity in research_card["providers"].items()
                },
            },
        ]
    )


def strategy_hash(config, sources):
    """Compute a release policy identity from planner, runtime and portable role digests.

    Role digests use research-provider:<role> keys. Project assets and local paths
    have separate evidence identities and are intentionally outside this hash.
    """
    implementation = strategy_implementation_hash(config, sources)
    if "leadResearch" not in config:
        return implementation
    from .lead import policy_card

    lead = policy_card(config["leadResearch"])
    lead["providers"] = {
        role: {
            "kind": kind,
            "strategyFingerprint": sources.get(f"research-provider:{role}"),
        }
        for role, kind in lead["providers"].items()
    }
    return lead_strategy_hash(implementation, lead)


MATF_ASSETS = {
    "original": "benchmark/matf_arch/original.json",
    "iq": "benchmark/matf/pipeline.py",
    "train": "benchmark/matf/scenes.py",
    "development": "benchmark/matf/scenes.py",
    "holdout": "benchmark/matf/scenes.py",
    "quality": "benchmark/matf_arch/quality.py",
    "area_tool": "benchmark/matf_arch/resource.py",
}
CORE_FILES = (
    "ispopt/explore/decode.py",
    "ispopt/explore/engine.py",
    "ispopt/explore/provider.py",
    "ispopt/workflow/cli.py",
    "ispopt/workflow/project.py",
    "ispopt/workflow/experiment.py",
)
MAX_REPEATS = 10
_PLUGIN = re.compile(r"trusted:([^:]+\.py):([A-Za-z_]\w*)\Z")


def assert_fields(data, keys, *, optional=frozenset()):
    if not isinstance(data, dict) or not keys <= set(data) <= keys | optional:
        raise ValueError(
            "unexpected project fields; expected " + ", ".join(sorted(keys))
        )


def owner_file(project_dir, value):
    if not isinstance(value, str) or not value or "\0" in value:
        raise ValueError("project asset paths must name files")
    path = Path(value)
    if path.is_absolute():
        raise ValueError("project asset paths must be relative to the project")
    resolved = (project_dir / path).resolve()
    if not resolved.is_relative_to(project_dir) or not resolved.is_file():
        raise ValueError(
            "project assets must be existing files within the project directory"
        )
    return resolved


def digest(path):
    result = sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(1024 * 1024):
            result.update(chunk)
    return result.hexdigest()


def module_path(module):
    path = ROOT.joinpath(*module.split(".")).with_suffix(".py")
    if not path.is_file():
        raise ValueError("selected strategy is unavailable in this checkout")
    return path


def _parser_identity():
    """A missing parser changes the research questions on a resumed run."""
    try:
        import pycparser
    except ModuleNotFoundError as error:
        if error.name != "pycparser":
            raise
        return fingerprint({"available": False})
    return fingerprint({"available": True, "version": pycparser.__version__})


class Project:
    @classmethod
    def load(cls, manifest):
        path = manifest.resolve(strict=True)
        return cls(parse(path.read_bytes()), path.parent)

    def __init__(self, config, directory):
        assert_fields(
            config,
            {
                "version",
                "mode",
                "intent",
                "adapter",
                "assets",
                "strategy",
                "budget",
                "selection",
            },
            optional={"prestudy", "deepResearch", "leadResearch"},
        )
        self.directory = directory
        self.config = config
        self._frozen_assets = None
        self.adapter_spec = config["adapter"]
        self.strategy = config["strategy"]
        self.budget = config["budget"]
        assert_fields(self.budget, {"rounds", "batch", "repeats"})
        for key, maximum in (
            ("rounds", MAX_ROUNDS),
            ("batch", MAX_BATCH),
            ("repeats", MAX_REPEATS),
        ):
            value = self.budget[key]
            if type(value) is not int or not 1 <= value <= maximum:
                raise ValueError(f"budget {key} must be in 1..{maximum}")
        if type(config["version"]) is not int or config["version"] != 1:
            raise ValueError("project version must be 1")
        if config["mode"] not in ("single", "comparison"):
            raise ValueError("mode must be single or comparison")
        if config["intent"] not in ("smoke", "exploration"):
            raise ValueError("intent must be smoke or exploration")
        if config["selection"] not in ("cheapest", "exact-preferred"):
            raise ValueError("invalid selection policy")
        if not isinstance(self.strategy, str) or self.strategy not in STRATEGIES:
            raise ValueError("unknown workflow strategy")
        if config["mode"] == "comparison" and self.strategy == "direct":
            raise ValueError("comparisons require a system strategy")
        if "prestudy" in config:
            from .prestudy import policy_card

            if config["mode"] != "single" or self.strategy != "research":
                raise ValueError("prestudy requires a single-arm research project")
            policy_card(config["prestudy"])
        if "deepResearch" in config:
            from .foundation import policy_card

            if (
                config["mode"] != "single"
                or self.strategy != "research"
                or "prestudy" in config
            ):
                raise ValueError(
                    "deepResearch requires a standalone managed research project"
                )
            policy_card(config["deepResearch"])
        if "leadResearch" in config:
            from .lead import policy_card

            if (
                self.strategy != "research"
                or {"prestudy", "deepResearch"} & config.keys()
            ):
                raise ValueError(
                    "leadResearch requires a managed research project without other research modes"
                )
            policy_card(config["leadResearch"])
        if not isinstance(self.adapter_spec, str):
            raise ValueError("invalid project adapter")
        self.plugin = _PLUGIN.fullmatch(self.adapter_spec)
        if self.adapter_spec == "matf-arch":
            if config["assets"] != "matf-arch-v1":
                raise ValueError("matf-arch requires the matf-arch-v1 assets preset")
            self.paths = {name: ROOT / path for name, path in MATF_ASSETS.items()}
        elif self.plugin:
            if self.strategy in ("planner-b", "planner-c"):
                raise ValueError("planner-b and planner-c require the MATF graph")
            assets = config["assets"]
            assert_fields(assets, ASSETS, optional={"dependencies"})
            deps = assets.get("dependencies", [])
            if not isinstance(deps, list):
                raise ValueError("asset dependencies must be a list of relative paths")
            self.paths = {name: owner_file(directory, assets[name]) for name in ASSETS}
            self.paths.update(
                {
                    f"dependency-{index}": owner_file(directory, path)
                    for index, path in enumerate(deps)
                }
            )
            self.paths["adapter"] = owner_file(directory, self.plugin[1])
        else:
            raise ValueError("adapter must be matf-arch or trusted:module.py:factory")

    def frozen(self):
        paths = dict(self.paths)
        library = self.config.get("leadResearch", {}).get("library")
        if library:
            from .research_memory import load

            path = owner_file(self.directory, library["path"])
            if any(path.samefile(asset) for asset in self.paths.values()):
                raise ValueError(
                    "research library must be separate from evaluator assets"
                )
            load(self.directory, library)
            paths["lead:library"] = path
        paths.update({f"core:{file}": ROOT / file for file in CORE_FILES})
        if self.strategy != "direct":
            released = STRATEGIES["released"]
            paths["planner:released"] = module_path(released)
            paths[f"planner:{self.strategy}"] = module_path(STRATEGIES[self.strategy])
            if self.strategy == "research":
                paths["planner:intcode"] = module_path("ispopt.intcode")
                if "prestudy" in self.config:
                    for name in (
                        "theory",
                        "theory_check",
                        "prestudy",
                        "study_evidence",
                    ):
                        paths[f"planner:{name}"] = module_path(
                            f"ispopt.workflow.{name}"
                        )
                if "leadResearch" in self.config:
                    for name in (
                        "lead",
                        "lead_evidence",
                        "lab_probe",
                        "lab_program",
                        "lab_experiment",
                        "science",
                        "science_worker",
                        "intervention",
                        "development_panel",
                        "attribution",
                        "research_memory",
                        "research_lineage",
                        "research_depth",
                        "strategy_replay",
                        "theory",
                        "theory_check",
                        "prestudy",
                        "study_evidence",
                        "oracle",
                        "distinguish",
                    ):
                        paths[f"planner:{name}"] = module_path(
                            f"ispopt.workflow.{name}"
                        )
                if "deepResearch" in self.config:
                    for name in (
                        "theory",
                        "theory_check",
                        "prestudy",
                        "study_evidence",
                        "foundation",
                        "oracle",
                        "distinguish",
                        "investigation",
                        "investigation_evidence",
                    ):
                        paths[f"planner:{name}"] = module_path(
                            f"ispopt.workflow.{name}"
                        )
                for component in (
                    "challenges",
                    "inquiry",
                    "research_agenda",
                    "contrasts",
                    "source_math",
                    "parameter_flow",
                    "information",
                    "state_codes",
                    "model_context",
                    "runtime",
                    "factorial",
                ):
                    paths[f"planner:{component}"] = module_path(
                        f"ispopt.workflow.{component}"
                    )
        hashes = {}
        seen = {}
        for role, path in sorted(paths.items()):
            if path not in seen:
                seen[path] = digest(path)
            hashes[role] = seen[path]
        if self.strategy == "research":
            hashes["planner:parser"] = _parser_identity()
        if self.config.get("leadResearch", {}).get("version") == 2:
            from importlib.metadata import PackageNotFoundError, version

            try:
                numpy_version = version("numpy")
            except PackageNotFoundError:
                numpy_version = None
            hashes["planner:numericalRuntime"] = fingerprint(
                [sys.version_info[:3], numpy_version]
            )
        if library and hashes["lead:library"] != library["sha256"]:
            raise ValueError("research library changed while freezing")
        self._frozen_assets = {role: hashes[role] for role in self.paths}
        return hashes

    def frozen_assets(self):
        """Reuse the most recent file-role digests when launching an isolated worker."""
        if self._frozen_assets is None:
            self.frozen()
        return dict(self._frozen_assets)

    def load_adapter(self, *, trust_plugin):
        if not self.plugin:
            from ispopt.explore.matf import Matf

            return Matf(
                research=self.strategy == "research",
                development_interventions=self.config.get("leadResearch", {}).get(
                    "developmentInterventions", False
                ),
            )
        if not trust_plugin:
            raise ValueError(
                "a trusted local adapter requires --trust-local-adapter at init"
            )
        path = self.paths["adapter"]
        # Execute the verified source directly, avoiding an old bytecode cache.
        source = path.read_bytes()
        module_name = (
            f"_ispopt_adapter_{fingerprint([str(path), sha256(source).hexdigest()])}"
        )
        module = ModuleType(module_name)
        module.__file__ = str(path)
        sys.modules[module_name] = module
        try:
            exec(compile(source, str(path), "exec"), module.__dict__)
            factory = getattr(module, self.plugin[2], None)
            if not callable(factory):
                raise ValueError("trusted adapter factory is missing")
            adapter = factory(deepcopy(self.config), self.directory)
        except Exception:
            sys.modules.pop(module_name, None)
            raise
        if not isinstance(getattr(adapter, "name", None), str) or not isinstance(
            getattr(adapter, "objective", None), dict
        ):
            raise ValueError("adapter must supply a task name and a JSON objective")
        for method in ("identity", "baseline", "normalize", "evaluate", "audit"):
            if not callable(getattr(adapter, method, None)):
                raise ValueError(f"adapter must supply {method}()")
        return adapter

    @property
    def public(self):
        return {
            "mode": self.config["mode"],
            "intent": self.config["intent"],
            "adapter": "local" if self.plugin else "matf-arch",
            "selection": self.config["selection"],
            "budget": self.budget,
        }

    def groups(self):
        arms = (
            ("direct", "system") if self.config["mode"] == "comparison" else ("single",)
        )
        return [
            {
                "id": f"{arm}-{repeat:02}",
                "arm": arm,
                "repeat": repeat,
                "strategy": "direct" if arm == "direct" else self.strategy,
            }
            for repeat in range(1, self.budget["repeats"] + 1)
            for arm in arms
        ]


def planner(strategy):
    module = STRATEGIES[strategy]
    return (lambda _: {}) if module is None else importlib.import_module(module).plan
