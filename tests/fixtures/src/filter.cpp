namespace dsp {

template <typename T, int N>
class MovingAverage {
public:
    T step(T sample);
private:
    T history_[N];
    int next_;
};

template <typename T, int N>
__attribute__((noinline)) T MovingAverage<T, N>::step(T sample)
{
    history_[next_++ % N] = sample;
    T sum = 0;
    for (int i = 0; i < N; i++)
        sum += history_[i];
    return sum / N;
}

#ifdef V2
MovingAverage<int, 32> average;
#else
MovingAverage<int, 8> average;
#endif

} // namespace dsp

extern "C" int filter_step(int sample) { return dsp::average.step(sample); }
