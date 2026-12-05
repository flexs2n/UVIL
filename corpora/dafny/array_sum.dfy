method ArrayPrefixCheck(a: array<int>)
  requires a.Length > 0
  requires a[0] >= 0
{
  var i := 0;
  while i < a.Length
    invariant 0 <= i <= a.Length
  {
    i := i + 1;
  }
  assert i == a.Length;
}
