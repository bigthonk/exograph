a = "plain #{call_one(1)} text #{nested("in #{deeper(2)}")}"
b = 'single #{not_code(1)}'
c = `shell #{in_shell(1)}`
d = /regex #{in_regex(1)}/i
e = :"sym #{in_sym(1)}"
f = :'raw #{not_sym(1)}'
g = %(paren (nested) #{in_percent(1)})
h = %q(raw (nested) #{not_q(1)})
i = %Q[bracket [nested] #{in_big_q(1)}]
j = %w[word #{not_w(1)}]
k = %W[word#{in_big_w(1)} other]
l = %i[a b]
m = %I[a#{in_big_i(1)}]
n = %r{slash / #{in_r(1)}}x
o = %x(cmd #{in_x(1)})
p1 = %s(symbol #{not_s(1)})
q = ?a
r = ?\n
s = x ? a(1) : b(1)
t = "a" "b" 'c'
u = "line one
line two #{multi(1)}"
v = "esc \" \#{not_code(2)} \\"
w = '\''
x1 = "\u{1F600 1F601}"
y = 1_000.5e3 + 0x1f + 0b1 + 0o7 + 1r + 2i
z = a / b / c
z2 = a /b/
z3 = a %b
z4 = a ? b : c
z5 = a << b
z6 = list<<item
item
h1 = <<EOS
plain #{in_heredoc(1)}
EOS
h2 = <<-EOS
  dash #{in_dash(1)}
  EOS
h3 = <<~EOS
  squiggly #{in_squiggly(1)}
EOS
h4 = <<'EOS'
raw #{not_raw(1)}
EOS
h5 = <<~"EOS"
  quoted #{in_quoted(1)}
EOS
h6 = <<~`EOS`
  cmd #{in_cmd(1)}
EOS
two(<<A, <<B)
first #{in_a(1)}
A
second #{in_b(1)}
B
chain = <<~SQL.strip.then { |s| run(s) }
  select #{column(1)}
SQL
call(<<~ONE, key: after(1))
  text
ONE
sym = :+
sym2 = :[]=
sym3 = :a?
sym4 = :b!
sym5 = :c=
hash = { "str": 1, sym: 2, :old => 3, "#{dyn(1)}": 4 }
range = (1..10)
range2 = 1...finish(1)
char = $1
glob = $stdout.puts "x"
back = $~
inst = @a.b
klass = @@a.b
cond = a if b
lit = __LINE__
com = 1 # trailing #{not_comment(1)}
=begin
not_block(1)
=end
after_all(1)

# The text.
def text(n) = "#{n} #{label(n)}"
__END__
not_after_end(1)
