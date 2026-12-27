# Compare ordinary, unescaped code locations to the writer's independent read-set.
# Refuse unsupported encodings rather than silently dropping a target.
def anchor:
  if any((.repo, .path, .symbol) | strings; test("[%#\\s]")) then
    error("check encoded anchors separately")
  else
    "code://" + .repo + (if .path then "/" + .path else "" end) +
    (if .symbol then
       "#" + (.symbol | if test("^L[0-9]+(-L[0-9]+)?$") then sub("^L"; "%4C") else . end)
     elif .lines then
       "#L\(.lines[0])" + (if .lines[1] == .lines[0] then "" else "-L\(.lines[1])" end)
     else "" end) + "@" + .commit
  end;

# Use the detailed acknowledgement to identify relations. Every other entry
# must match an attributed observation, even when read covered only a range.
select(length == 1 and ($note | length) == 1 and ($request | length) == 1)
| .[0] as $app
| $note[0] as $doc
| $request[0] as $req
| $app
| select($req.vault == .vault and $req.note == .note)
| select(($req.expected_checksum | type) == "string" or
         (($req | has("expected_checksum") | not) and ($req.title | type) == "string"))
| select(.cut != true and .author.origin == "record" and .write_id)
| select((.text | type) == "array" and (.text | length) == (.written | length))
| select($doc.truncated == false and $doc.cut != true)
| select($doc.loc.vault == .vault and $doc.loc.note == .note and $doc.loc.checksum == .checksum)
| [range(0; .written | length) as $i
   | select(.text[$i] | test("^- [a-z][a-z0-9_]* \\[\\[.+\\]\\]$") | not)
   | .written[$i]] as $obs
| select(($obs | length) > 0 and ($obs | length) == ($req.observations | length))
| [$obs[] | {vault: $app.vault, note: $app.note, checksum: $app.checksum,
             line_id, lines: [.line, .line]}] as $locations
| select(all($locations[]; . as $loc | any($doc.lines[];
    .cut != true and .write_id == $app.write_id and .author == $app.author and .loc == $loc)))
| select(.served.cut != true and (.served.redacted // 0) == 0)
| select(all((.served.notes, .served.code, .served.commits); type == "array"))
| (if $links == null then []
   else
     $links[0] as $page
     | select(($links | length) == 1 and $page.more == false and $page.cut != true)
     | select(all($page.edges[]; .cut != true))
     | [$locations[] as $loc | [$page.edges[]
         | select(.kind == "evidence" and .from == $loc) | .to] | sort] as $sets
     | select(($sets[0] | length) > 0 and all($sets[]; . == $sets[0]))
     | $sets[0]
   end) as $targets
| select(([$targets[] | select(.note)] | sort)
         == (.served.notes | map({vault, note: .path, checksum}) | sort))
| select(([$targets[] | select(.path) | anchor] | sort) == (.served.code | sort))
| select(([$targets[] | select(.repo and (.path | not)) | anchor] | sort)
         == (.served.commits | sort))
| {acknowledged_at: $ack, vault, note, write_id, author, written: $obs, checksum,
   before_checksum: $req.expected_checksum, evidence: $targets}
