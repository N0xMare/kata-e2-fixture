# reverse: output all input lines in reverse order.

usage_reverse() {
	printf 'usage: linekit reverse [FILE...]\n'
}

cmd_reverse() {
	OPTIND=1
	while getopts ':h' _opt; do
		case $_opt in
		h)
			usage_reverse
			exit 0
			;;
		*) lk_bad_option reverse "$OPTARG" ;;
		esac
	done
	shift $((OPTIND - 1))
	lk_check_files reverse "$@"
	awk '{ lines[NR] = $0 } END { for (i = NR; i >= 1; i--) print lines[i] }' "$@"
}
