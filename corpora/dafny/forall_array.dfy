method AllNonNeg(a: array<int>)
  requires forall i :: 0 <= i < a.Length ==> a[i] >= 0
{
  assert a.Length == 0 || a[0] >= 0;
}
