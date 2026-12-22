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
    virtualenv_install_with_resources
  end

  test do
    assert_match "locate", shell_output("#{bin}/allfather --help")
  end
end
