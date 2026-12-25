# Bash completion for keys. Installed by install.sh into
# ~/.local/share/bash-completion/completions/keys, where bash-completion
# finds it the first time you press Tab after `keys`.
#
# Key names and projects come from `keys _complete`, which lists names from
# the keyring's attributes and never reads a secret.

_keys_words() {
  command keys _complete "$1" 2>/dev/null
}

_keys() {
  local cur prev words cword
  _init_completion -n = || return

  local commands="add list ls copy cp edit run env init import scan hook log encrypt unlock lock password repair backup vars projects check rotate remind skill doctor rm remove"

  # The first word after `keys`.
  local i cmd="" cmd_index=0
  for ((i = 1; i < cword; i++)); do
    if [[ ${words[i]} != -* ]]; then
      cmd=${words[i]}
      cmd_index=$i
      break
    fi
  done

  if [[ -z $cmd ]]; then
    COMPREPLY=($(compgen -W "$commands --help --version" -- "$cur"))
    return
  fi

  # keys run [PROJECT] -- COMMAND...: after `--`, complete the command itself.
  if [[ $cmd == run ]]; then
    for ((i = cmd_index + 1; i < cword; i++)); do
      if [[ ${words[i]} == -- ]]; then
        _command_offset $((i + 1))
        return
      fi
    done
  fi

  # Values of options.
  case $prev in
    --provider)
      local IFS=$'\n'
      COMPREPLY=($(compgen -W "$(_keys_words providers)" -- "$cur"))
      return ;;
    --project | --add-project | --remove-project)
      COMPREPLY=($(compgen -W "$(_keys_words projects)" -- "$cur"))
      return ;;
    -o | --output)
      _filedir
      return ;;
    --search)
      compopt -o filenames 2>/dev/null
      COMPREPLY=($(compgen -d -- "$cur"))
      return ;;
    --after)
      COMPREPLY=($(compgen -W "30m 1h 4h 8h never" -- "$cur"))
      return ;;
    --with-screen)
      COMPREPLY=($(compgen -W "on off" -- "$cur"))
      return ;;
    --expires)
      COMPREPLY=($(compgen -W "30d 90d 6m 1y never" -- "$cur"))
      return ;;
    --key)
      COMPREPLY=($(compgen -W "$(_keys_words names)" -- "$cur"))
      return ;;
    --var | --rename | --timeout | -n | --number)
      return ;;
  esac

  # How many positional words the command has had so far.
  local positional=0
  for ((i = cmd_index + 1; i < cword; i++)); do
    case ${words[i]} in
      --provider | --project | --add-project | --remove-project | --var | --rename | \
        --expires | --timeout | --key | --harness | --search | -o | --output | -n | --number) ((i++)) ;;
      -*) ;;
      *) ((positional++)) ;;
    esac
  done

  local flags=""
  case $cmd in
    add) flags="--from-clipboard --provider --project --var --expires --ask --force" ;;
    list | ls) flags="--json --project" ;;
    copy | cp) flags="--timeout" ;;
    edit) flags="--rename --provider --project --add-project --remove-project --var --expires --no-expiry --ask --no-ask" ;;
    run) flags="--key --mask --no-mask --dry-run --quiet --" ;;
    env) flags="--key --output --remove --add-gitignore --force --replace --dry-run" ;;
    init) flags="--key --output --force" ;;
    import) flags="--project --yes --move --dry-run" ;;
    scan) flags="--no-history --staged --json" ;;
    log) flags="--number --json --clear --off --on" ;;
    encrypt) flags="--yes --dry-run --vault --keep --gnome" ;;
    lock) flags="--with-screen --after" ;;
    password) flags="--forgot --start-over" ;;
    vars | projects | doctor) flags="--json" ;;
    check) flags="--json --providers" ;;
    rotate) flags="--from-clipboard --expires --search --no-check --done --json" ;;
    remind) flags="--quiet --json" ;;
    skill) flags="--project --harness" ;;
    rm | remove) flags="--yes" ;;
  esac

  if [[ $cur == -* ]]; then
    COMPREPLY=($(compgen -W "$flags --help" -- "$cur"))
    return
  fi

  if ((positional == 0)); then
    case $cmd in
      copy | cp | edit | rm | remove | check | rotate | log)
        COMPREPLY=($(compgen -W "$(_keys_words names)" -- "$cur")) ;;
      run | env | init | vars)
        COMPREPLY=($(compgen -W "$(_keys_words projects)" -- "$cur")) ;;
      skill | hook)
        COMPREPLY=($(compgen -W "install status uninstall" -- "$cur")) ;;
      remind)
        COMPREPLY=($(compgen -W "on off status now" -- "$cur")) ;;
      backup)
        compopt -o filenames 2>/dev/null
        COMPREPLY=($(compgen -d -- "$cur")) ;;
      import | scan)
        compopt -o filenames 2>/dev/null
        COMPREPLY=($(compgen -f -- "$cur")) ;;
    esac
  elif [[ $cmd == scan ]]; then
    compopt -o filenames 2>/dev/null
    COMPREPLY=($(compgen -f -- "$cur"))
  elif [[ $cmd == check ]]; then
    COMPREPLY=($(compgen -W "$(_keys_words names)" -- "$cur"))
  elif [[ $cmd == run ]]; then
    COMPREPLY=($(compgen -W "--" -- "$cur"))
  fi
}

complete -F _keys keys
