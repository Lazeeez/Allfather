# Homebrew Formula for Allfather CLI & 10-tool MCP server (v0.2.0).
class Allfather < Formula
  include Language::Python::Virtualenv

  desc "Universal code search, calibrated bug localization, and local MCP server"
  homepage "https://allfather.dev/"
  url "https://files.pythonhosted.org/packages/source/a/allfather/allfather-0.2.0.tar.gz"
  sha256 "29593916050748931018610be4c3f308bd38e0433602465042254aa161857ce8"
  license "MIT"

  depends_on "python@3.12"

  def install
    venv = virtualenv_create(libexec, "python3.12")
    # Install wheel/sdist and runtime dependencies into the isolated Homebrew virtualenv.
    # (For homebrew-core submission, pin all transitive deps as `resource` stanzas via homebrew-pypi-poet.)
    system libexec/"bin/python", "-m", "pip", "install", "--no-cache-dir", buildpath
    bin.install_symlink libexec/"bin/allfather"
  end

  test do
    assert_match "locate", shell_output("#{bin}/allfather --help")
    doctor_out = shell_output("#{bin}/allfather doctor --json")
    assert_match '"assets"', doctor_out

    (testpath/"app.py").write("def handle_timeout(limit):\n    return limit * 2\n")
    loc_out = shell_output("#{bin}/allfather locate --path #{testpath} --no-semantic --json -- handle_timeout")
    assert_match "handle_timeout", loc_out
  end
end
