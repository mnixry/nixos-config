let
  profiles = {
    darwin = import ../../profiles/darwin;
    home = import ../../profiles/home;
  };
in
{
  class = "darwin";
  system = "aarch64-darwin";
  stateVersion = 7;
  homeStateVersion = "26.11";

  user.name = "mix";

  profiles = {
    darwin = with profiles.darwin; [ workstation ];
    home = with profiles.home; [
      common
      darwin
    ];
  };
}
