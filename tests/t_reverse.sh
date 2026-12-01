# reverse

run '' reverse
check 'no input prints nothing' 0 ''

run 'a\n' reverse
check 'single line' 0 'a\n'

run 'a\nb\nc\n' reverse
check 'multiple lines reversed' 0 'c\nb\na\n'

run 'a\nb' reverse
check 'final line without trailing newline' 0 'b\na\n'

printf 'a\nb\n' >"$WORK/reverse-1"
printf 'c\nd' >"$WORK/reverse-2"
run '' reverse "$WORK/reverse-1" "$WORK/reverse-2"
check 'multiple files reversed together' 0 'd\nc\nb\na\n'

run 'x\ny\n' reverse -
check 'reads - as standard input' 0 'y\nx\n'
