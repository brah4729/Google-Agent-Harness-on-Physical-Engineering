{
  description = "PLE symbolic-blackboard harness dev tooling (Nix + LiteLLM local proxy)";

  inputs.nixpkgs.url = "github:NixOS/nixpkgs/nixos-26.11";

  outputs = { self, nixpkgs }:
    let
      systems = [
        "x86_64-linux"
        "aarch64-linux"
        "x86_64-darwin"
        "aarch64-darwin"
      ];
      forAllSystems = f: nixpkgs.lib.genAttrs systems (system: f nixpkgs.legacyPackages.${system});
    in {
      packages = forAllSystems (pkgs:
        let
          litellmProxy = pkgs.stdenvNoCC.mkDerivation {
            pname = "ple-litellm-proxy";
            version = "0.1.0";
            dontUnpack = true;
            nativeBuildInputs = [ pkgs.makeWrapper ];
            installPhase = ''
              runHook preInstall
              mkdir -p $out/bin $out/share/ple-litellm
              cp ${./nix/litellm-proxy.sh} $out/bin/litellm-proxy
              cp ${./nix/litellm.ai-studio.config.yaml} $out/share/ple-litellm/litellm.ai-studio.config.yaml
              cp ${./nix/litellm.vertex.config.yaml} $out/share/ple-litellm/litellm.vertex.config.yaml
              chmod +x $out/bin/litellm-proxy
              wrapProgram $out/bin/litellm-proxy \
                --prefix PATH : ${pkgs.lib.makeBinPath [ pkgs.bash pkgs.coreutils pkgs.gnugrep pkgs.gnused pkgs.litellm ]} \
                --set-default LITELLM_CONFIG_DIR "$out/share/ple-litellm" \
                --set-default PLE_SUBMISSION_YAML "${./submission.yaml}"
              runHook postInstall
            '';
          };

          litellmProxyImage = pkgs.dockerTools.buildLayeredImage {
            name = "ple-litellm-proxy";
            tag = "local";
            contents = [
              litellmProxy
              pkgs.bash
              pkgs.coreutils
              pkgs.cacert
            ];
            config = {
              Entrypoint = [ "${litellmProxy}/bin/litellm-proxy" ];
              ExposedPorts = { "4000/tcp" = {}; };
              Env = [
                "LITELLM_HOST=0.0.0.0"
                "LITELLM_PORT=4000"
                "SSL_CERT_FILE=${pkgs.cacert}/etc/ssl/certs/ca-bundle.crt"
              ];
            };
          };
        in {
          default = litellmProxy;
          litellm = pkgs.litellm;
          litellm-proxy = litellmProxy;
        } // nixpkgs.lib.optionalAttrs pkgs.stdenv.hostPlatform.isLinux {
          litellm-proxy-image = litellmProxyImage;
        });

      apps = nixpkgs.lib.genAttrs systems (system: rec {
        default = litellm-proxy;
        litellm-proxy = {
          type = "app";
          program = "${self.packages.${system}.litellm-proxy}/bin/litellm-proxy";
        };
      });

      devShells = forAllSystems (pkgs: {
        default = pkgs.mkShell {
          packages = with pkgs; [
            self.packages.${pkgs.stdenv.hostPlatform.system}.litellm-proxy
            litellm
            python312
            uv
            git
            openssl
            docker-client
            jq
            curl
          ];
          shellHook = ''
            export LITELLM_CONFIG_DIR="$PWD/nix"
            export PLE_SUBMISSION_YAML="$PWD/submission.yaml"
            echo "PLE dev shell: litellm $(litellm --version 2>/dev/null || echo available)"
            echo "Start proxy: nix run .#litellm-proxy"
          '';
        };
      });
    };
}
