defmodule SnoopScan.MixProject do
  use Mix.Project

  @version "0.1.0"
  @source_url "https://github.com/SnoopScan/snoopscan-core/tree/main/sdk/elixir"

  def project do
    [
      app: :snoopscan,
      version: @version,
      elixir: "~> 1.15",
      start_permanent: Mix.env() == :prod,
      deps: deps(),
      name: "SnoopScan",
      description: "Elixir client for SnoopScan, the web scraping API for AI agents.",
      source_url: @source_url,
      homepage_url: "https://snoopscan.com",
      package: package(),
      docs: docs()
    ]
  end

  def application do
    [extra_applications: [:logger]]
  end

  defp deps do
    [
      {:req, "~> 0.5"},
      {:plug, "~> 1.16", only: :test},
      {:ex_doc, ">= 0.0.0", only: :dev, runtime: false}
    ]
  end

  defp package do
    [
      licenses: ["MIT"],
      links: %{
        "Homepage" => "https://snoopscan.com",
        "Docs" => "https://snoopscan.com/docs",
        "Source" => @source_url
      },
      files: ~w(lib mix.exs README.md LICENSE CHANGELOG.md)
    ]
  end

  defp docs do
    [
      main: "readme",
      source_ref: "main",
      extras: ["README.md", "CHANGELOG.md", "LICENSE"]
    ]
  end
end
