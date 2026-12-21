foo
foo()
foo bar
foo bar, baz
foo bar baz
foo.bar
foo.bar baz
foo&.bar(1)
Foo.bar
Foo::bar
Foo::Bar
Foo::Bar()
Foo::Bar.baz
Foo::Bar::baz 1
::Top.call
::Top::Inner.call
self.run
self.class.run
@ivar.run
@@cvar.run
$global.run
foo.bar.baz
foo(1).bar
foo(1)::Baz.x
"str".size
[1, 2].map { |x| x.succ }
{ a: 1 }.fetch(:a)
(a + b).abs
x.y = z
x.y += w(1)
foo?
foo!
bar? 1
puts x
puts(x)
puts -x
puts - x
puts [1]
puts[1]
puts *args
puts * args
puts &blk
puts :sym
puts ::Const
puts "s"
puts 's'
puts `cmd`
puts ?a
puts %w[a b]
puts /re/
puts / 2
puts <<~TEXT
  body #{interp(1)} text
TEXT
puts !x
puts ->(y) { y.call }
puts -> do z end
puts not_called
puts key: value, other: call(1)
puts if: 1, class: 2
a = foo bar
a ||= foo bar
a, b = foo bar
a = b, foo
x = y ? foo(1) : bar(2)
x = y && foo(1)
x = !foo bar
x = not foo bar
return foo bar
break foo bar
next foo bar
yield foo bar
foo bar if baz qux
foo bar unless baz qux
foo while bar baz
foo until bar baz
foo rescue bar baz
foo and bar baz
foo or bar baz
foo do |a, b = c(1)| a end
foo { |a; b| a }
foo.each do |x| x.y end
foo x do end
foo x.y do end
while cond x do work end
until cond(x) do work end
for i in list(1) do work i end
if a then b(1) elsif c then d(1) else e(1) end
unless a; b 1; end
case foo bar
when baz(1), qux then one(1)
else three 1
end
case value(1)
in [a, b] then two(1)
in { k: } if guard(1) then four(1)
else five 1
end
begin
  risky 1
rescue Err, Other => e
  handle e
rescue *LIST
  again(1)
else
  fine 1
ensure
  done 1
end
defined? foo
defined?(foo(1))
alias new_name old_name
alias :a :b
undef gone, :also
super
super(1)
super 1
obj.method(:name)
obj.public_send :name, 1
proc { |x| x }.call(1)
lambda do |x| x end.(2)
foo.()
foo::()
a.b.c.d(1).e.f 2
a
  .b(1)
  .c 2
a.
  b(3)
a &.b
x = a \
  b
[foo(1), bar 2]
[foo bar]
{ k => foo(1), j: bar(2) }
foo(bar baz)
foo(a, bar baz)
foo[bar(1)]
foo.bar[1].baz 2
-> x { x.y }
->(x) do x.y end
print(*list, **opts, &blk)
p(a: 1)
p a ? b(1) : c(2)
obj&.meth arg
Const
Const.new
Const::new
Const 1
Const "s"
nil.to_a
true & false.to_s
__method__.to_s
__FILE__.upcase

def last_one(a)
  a.finish 1
end
