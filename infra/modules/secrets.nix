{
  config,
  pkgs,
  ...
}:
{
  sops = {
    defaultSopsFile = ../secrets.yaml;

    secrets = {
      # /run/secrets/git_user_config
      git_user_config = {
        mode = "0444";
      };

      # /run/secrets/ups_password
      ups_password = {
        owner = "root";
        group = "nut";
        mode = "0440";
      };

      # /run/secrets/github_runner_token
      github_runner_token = {
        owner = "github-runner";
        mode = "0440";
      };

      # /run/secrets/haitv_password
      haitv_password = {
        neededForUsers = true;
      };

      # /run/secrets/telegram_bot_token
      telegram_bot_token = {
        owner = "root";
        mode = "0440";
      };

      # /run/secrets/telegram_chat_id
      telegram_chat_id = {
        owner = "root";
        mode = "0440";
      };
    };
  };
}
