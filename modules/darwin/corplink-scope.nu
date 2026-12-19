def sc [commands: list<string>] {
    $commands | str join "\n" | ^/usr/sbin/scutil -p
}

def service [key: string] {
    sc [$"show ($key)"]
    | lines
    | parse --regex '^  (?<key>\S+)\s*:\s*(?<value>\S+)\s*$'
    | reduce --fold {} {|row, result|
        $result | upsert $row.key $row.value
    }
}

def dns-servers [key: string] {
    sc [$"show ($key)/DNS"]
    | lines
    | str trim
    | skip until {|line| $line == 'ServerAddresses : <array> {'}
    | skip 1
    | take until {|line| $line == '}'}
    | parse --regex '^[0-9]+\s*:\s*(?<addr>\S+)$'
    | get addr
}

def scope-corplink [] {
    for file in (glob '/usr/local/corplink/vpn.utun*.conf') {
        let vpn = try {
            open --raw $file | from json
        } catch {
            null
        }
        if $vpn == null { continue }

        let tun = $vpn.TunName? | default ''
        if $tun !~ '^utun[0-9]+$' { continue }

        let key = $"State:/Network/Service/($tun)"
        let endpoints = $vpn.ProtectedRoute | get Network
        let active = ['IPv4' 'IPv6'] | any {|family|
            let ip = service $"($key)/($family)"
            ($ip.InterfaceName? == $tun) and ($ip.ServerAddress? in $endpoints)
        }
        if not $active { continue }

        let rank = (service $key).PrimaryRank?
        if $rank != null and $rank != 'Scoped' {
            # Corplink's Never rank scopes only the default; Scoped covers every route.
            sc [$"get ($key)" 'd.add PrimaryRank Scoped' $"set ($key)"] | ignore
            if (service $key).PrimaryRank? != 'Scoped' {
                error make {msg: $"Failed to scope Corplink service ($tun)"}
            }
            print $"Corplink ($tun): Scoped"
        }

        # Corplink registers loopback DNS on utun*; ::1 bound to utun* blackholes, and all DNS should go via mihomo TUN.
        let servers = dns-servers $key
        let keep = $servers | where {|addr| not (($addr | str starts-with '127.') or $addr == '::1')}
        if ($servers | is-not-empty) and ($keep != $servers) {
            if ($keep | is-empty) {
                sc [$"remove ($key)/DNS"] | ignore
            } else {
                sc [
                    $"get ($key)/DNS"
                    $"d.add ServerAddresses * ($keep | str join ' ')"
                    $"set ($key)/DNS"
                ] | ignore
            }
            if (dns-servers $key) != $keep {
                error make {msg: $"Failed to strip loopback DNS from Corplink ($tun)"}
            }
            let after = if ($keep | is-empty) { 'removed' } else { $keep | str join ',' }
            print $"Corplink ($tun): DNS ($servers | str join ',') -> ($after)"
        }
    }
}

def main [] {
    let parent = job id
    job spawn {
        try {
            watch /usr/local/corplink --quiet --recursive false --glob '**/vpn.utun*.conf'
            | prepend {operation: 'Initial'}
            | each {|_| {event: 'snapshot'} | job send $parent }
            | ignore
        } catch {|err|
            {error: $err.msg} | job send $parent
        }
    } | ignore

    job spawn {
        try {
            loop {
                # Subscribe before scanning; n.wait blocks until the next change.
                sc [
                    'n.add ^State:/Network/Service/utun[0-9]+(/IPv4|/IPv6|/DNS)?$ pattern'
                    'list ^State:/Network/Service/utun[0-9]+$'
                    'n.wait'
                ]
                | lines
                | each {|line|
                    if ($line | str contains 'subKey [') {
                        {event: 'service'} | job send $parent
                    } else if ($line | str trim) not-in ['' 'no keys.'] {
                        error make {msg: $"scutil: ($line)"}
                    }
                }
                | ignore
            }
        } catch {|err|
            {error: $err.msg} | job send $parent
        }
    } | ignore

    loop {
        let event = job recv
        if $event.error? != null { error make {msg: $event.error} }
        scope-corplink
    }
}
