from pathlib import Path

from setuptools import setup
from setuptools.command.build_py import build_py


class BuildPyWithKit(build_py):
    def _kit_files(self):
        source_root = Path(__file__).resolve().parent
        target_root = Path(self.build_lib) / "igniterail" / "_kit"
        patterns = (
            "manifest.json",
            "agents/*.md",
            "skills/*/SKILL.md",
            "commands/igniterail.md",
            "templates/chart_template.html",
        )
        for pattern in patterns:
            for source in sorted(source_root.glob(pattern)):
                if source.is_file():
                    yield source, target_root / source.relative_to(source_root)

    def run(self):
        super().run()
        for source, target in self._kit_files():
            self.mkpath(str(target.parent))
            self.copy_file(str(source), str(target))

    def get_outputs(self, include_bytecode=1):
        outputs = super().get_outputs(include_bytecode)
        return outputs + [str(target) for _, target in self._kit_files()]


setup(cmdclass={"build_py": BuildPyWithKit})
