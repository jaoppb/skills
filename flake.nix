{
  description = "Development shell for jaoppb/skills";

  inputs = {
    tools.url = "github:jaoppb/tools/v0.8.0";
    nixpkgs.follows = "tools/nixpkgs";
  };

  outputs = { nixpkgs, tools, ... }: {
    devShells = nixpkgs.lib.genAttrs (builtins.attrNames tools.packages) (system: {
      default = nixpkgs.legacyPackages.${system}.mkShell {
        packages = [ tools.packages.${system}.default ];
      };
    });
  };
}
