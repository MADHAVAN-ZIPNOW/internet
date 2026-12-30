# TEST ONLY, read-only. The recovery tests use fake cmdlets, so this checks that every
# real Windows cmdlet the scripts call exists and accepts the parameters they pass.
$network = Join-Path (Split-Path $PSScriptRoot) 'Network'
$bad = 0
$checked = 0
foreach ($file in Get-ChildItem $network -Filter *.ps1) {
    $tree = [System.Management.Automation.Language.Parser]::ParseFile($file.FullName, [ref]$null, [ref]$null)
    foreach ($call in $tree.FindAll({ param($n) $n -is [System.Management.Automation.Language.CommandAst] }, $true)) {
        $name = $call.GetCommandName()
        if ($name -notmatch '^\w+-(Net|DnsClient|ScheduledTask)') { continue }
        $command = Get-Command $name -ErrorAction SilentlyContinue
        if (-not $command) { "$($file.Name): $name does not exist"; $bad++; continue }
        foreach ($element in $call.CommandElements) {
            if ($element -is [System.Management.Automation.Language.CommandParameterAst]) {
                $checked++
                if (-not $command.Parameters.ContainsKey($element.ParameterName)) { "$($file.Name): $name has no -$($element.ParameterName)"; $bad++ }
            }
        }
    }
}
"checked $checked parameters, $bad problems"
exit $bad
