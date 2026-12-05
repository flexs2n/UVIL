function SumTo(n: nat): nat
  decreases n
{
  if n == 0 then 0 else n + SumTo(n - 1)
}

method CheckSum() {
  assert SumTo(3) == 6;
}
