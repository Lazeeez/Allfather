# Homebrew Formula template for Allfather CLI & 10-tool MCP server.
# Update `url` and `sha256` from the published PyPI sdist / GitHub Release tarball.
class Allfather < Formula
  include Language::Python::Virtualenv

  desc "Universal code search, calibrated bug localization, and local MCP server"
  homepage "https://allfather.dev/"
  url "https://files.pythonhosted.org/packages/source/a/allfather/allfather-0.2.0.tar.gz"
  sha256 "REPLACE_WITH_PYPI_SDIST_SHA256"
  license "MIT"

  depends_on "python@3.12"

  def install
    virtualenv_install_with_resources
  end

  test do
    assert_match "locate", shell_output("#{bin}/allfather --help")
  end
end
